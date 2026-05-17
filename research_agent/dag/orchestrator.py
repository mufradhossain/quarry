"""DAG Orchestrator — topological BFS execution engine.

Dispatches researcher subagents in parallel for independent DAG nodes,
runs extraction + critic after each node, handles retries, and manages
the double-loop plan revision cycle.
"""

from __future__ import annotations

import asyncio
import logging
from research_agent.agent.subagent import Subagent
from research_agent.agent.model_pool import ModelPool
from research_agent.core.tool_executor import ToolExecutor
from research_agent.dag.critic import validate
from research_agent.dag.extractor import extract_analysis
from research_agent.dag.models import (
    DAGNode,
    NodeResult,
    NodeStatus,
    ResearchDAG,
)
from research_agent.dag.planner import extend_dag
from research_agent.dag.registry import (
    MAX_DAG_REVISIONS,
    MAX_NODE_RETRIES,
    SEMAPHORES,
    STEPS_BY_COMPLEXITY,
    AgentRole,
)

logger = logging.getLogger(__name__)


class DAGOrchestrator:
    """Executes a ResearchDAG by dispatching subagents per node."""

    def __init__(
        self,
        model_pool: ModelPool,
        tool_executor: ToolExecutor,
        event_queue: asyncio.Queue,
        output_dir=None,
    ):
        self.model_pool = model_pool
        self.tool_executor = tool_executor
        self.event_queue = event_queue
        self.output_dir = output_dir
        self._revision_count = 0

    async def execute(
        self, dag: ResearchDAG, session_id: str
    ) -> dict[str, NodeResult]:
        """Run all DAG nodes to completion using topological BFS."""
        results: dict[str, NodeResult] = {
            n.id: NodeResult(node=n)
            for n in dag.nodes
        }

        while True:
            ready = self._get_ready_nodes(dag, results)
            if not ready:
                if not any(r.status == NodeStatus.RUNNING for r in results.values()):
                    break
                await asyncio.sleep(0.3)
                continue

            for node in ready:
                results[node.id].status = NodeStatus.RUNNING

            await asyncio.gather(
                *[
                    self._process_node(node, results, session_id)
                    for node in ready
                ],
                return_exceptions=True,
            )

        return await self._maybe_extend(dag, results, session_id)

    # ── Node Processing ────────────────────────────────────────────────────────

    def _get_ready_nodes(
        self, dag: ResearchDAG, results: dict[str, NodeResult]
    ) -> list[DAGNode]:
        """Nodes whose dependencies are all done/failed and status is pending."""
        return [
            n
            for n in dag.nodes
            if results[n.id].status == NodeStatus.PENDING
            and all(
                results[dep].status in (NodeStatus.DONE, NodeStatus.FAILED)
                for dep in n.depends_on
            )
        ]

    async def _process_node(
        self,
        node: DAGNode,
        results: dict[str, NodeResult],
        session_id: str,
        retry_count: int = 0,
    ) -> None:
        """Run one DAG node: research → extract → critic → maybe retry."""
        # Build prior context (decision #1: include failed upstream notes)
        prior_summaries: dict[str, str] = {}
        had_missing = False
        for dep_id in node.depends_on:
            dep = results[dep_id]
            if dep.status == NodeStatus.FAILED:
                prior_summaries[dep_id] = (
                    "UPSTREAM DATA MISSING — research independently if relevant."
                )
                had_missing = True
            elif dep.analysis:
                prior_summaries[dep_id] = dep.analysis.summary

        # Decision #6: apis_to_use as suggestion only
        api_hint = ""
        if node.apis_to_use:
            api_hint = (
                f"Suggested APIs: {', '.join(node.apis_to_use)}. "
                f"Use others if they'd better answer the question."
            )

        retry_note = ""
        if retry_count > 0 and results[node.id].critic_report:
            retry_note = (
                f"\nPrevious attempt failed review. Guidance: "
                f"{results[node.id].critic_report.retry_guidance}"
            )

        # Decision #5: steps by complexity
        steps = STEPS_BY_COMPLEXITY.get(node.estimated_complexity, 12)

        try:
            # Bug 4 fix: release researcher semaphore right after raw output
            async with SEMAPHORES[AgentRole.RESEARCHER]:
                raw = await self._run_researcher(
                    node=node,
                    prior_summaries=prior_summaries,
                    api_hint=api_hint,
                    retry_note=retry_note,
                    max_steps=steps,
                    session_id=session_id,
                )
            # semaphore released — extraction/critic/retry happen outside it

            # Bug 3 fix: each phase uses its own semaphore
            async with SEMAPHORES[AgentRole.EXTRACTOR]:
                analysis = await extract_analysis(
                    node_id=node.id,
                    question=node.question,
                    raw_findings=raw,
                    had_missing_upstream=had_missing,
                )

            async with SEMAPHORES[AgentRole.CRITIC]:
                critic_report = await validate(
                    question=node.question,
                    analysis=analysis,
                    prior_summaries=prior_summaries,
                )

            results[node.id].raw_findings = raw
            results[node.id].analysis = analysis
            results[node.id].critic_report = critic_report
            results[node.id].retry_count = retry_count

            # Decision #7: per-node retry, cap 2
            if (
                critic_report.retry_needed
                and retry_count < MAX_NODE_RETRIES
            ):
                logger.info(
                    "Node %s retry %d/%d: %s",
                    node.id,
                    retry_count + 1,
                    MAX_NODE_RETRIES,
                    critic_report.retry_guidance,
                )
                results[node.id].status = NodeStatus.PENDING
                await self._process_node(
                    node, results, session_id, retry_count + 1
                )
            else:
                results[node.id].status = NodeStatus.DONE

        except Exception as e:
            logger.error("Node %s failed (attempt %d): %s", node.id, retry_count, e)
            results[node.id].status = NodeStatus.FAILED

    async def _run_researcher(
        self,
        node: DAGNode,
        prior_summaries: dict[str, str],
        api_hint: str,
        retry_note: str,
        max_steps: int,
        session_id: str,
    ) -> str:
        """Spawn a Subagent for one DAG node and return its raw findings text."""
        # Build task description with context injection
        task_parts = [f"Research this sub-question: {node.question}"]

        if prior_summaries:
            context_lines = "\n".join(
                f"  [{nid}]: {s}" for nid, s in prior_summaries.items()
            )
            task_parts.append(f"\nPrior findings from dependent nodes:\n{context_lines}")

        if api_hint:
            task_parts.append(f"\n{api_hint}")

        if retry_note:
            task_parts.append(retry_note)

        task_str = "\n".join(task_parts)

        sa = Subagent(
            task=task_str,
            agent_id=f"dag-{node.id}",
            model_pool=self.model_pool,
            tool_executor=self.tool_executor,
            event_queue=self.event_queue,
            max_steps=max_steps,
            output_dir=self.output_dir,
        )

        result = await sa.run(session_id)

        if not result.success and result.error:
            raise RuntimeError(f"Subagent failed: {result.error}")

        return result.findings

    # ── Double-Loop Revision ───────────────────────────────────────────────────

    async def _maybe_extend(
        self,
        dag: ResearchDAG,
        results: dict[str, NodeResult],
        session_id: str,
    ) -> dict[str, NodeResult]:
        """Extend DAG with new nodes for critical gaps (max 1 revision)."""
        # Bug 7 fix: guard against unbounded revision
        if self._revision_count >= MAX_DAG_REVISIONS:
            logger.info("DAG revision limit reached — skipping extension.")
            return results

        critical_gaps = [
            gap
            for r in results.values()
            if r.analysis and r.analysis.confidence < 0.55
            for gap in r.analysis.gaps
        ]

        if not critical_gaps:
            return results

        logger.info("%d critical gaps found — extending DAG.", len(critical_gaps))
        new_nodes = await extend_dag(dag, critical_gaps)
        if not new_nodes:
            return results

        # Increment before executing — mid-execution calls can't exceed cap
        self._revision_count += 1

        dag.nodes.extend(new_nodes)
        for node in new_nodes:
            results[node.id] = NodeResult(node=node)

        while True:
            ready = self._get_ready_nodes(dag, results)
            if not ready:
                break
            for node in ready:
                results[node.id].status = NodeStatus.RUNNING
            await asyncio.gather(
                *[
                    self._process_node(node, results, session_id)
                    for node in ready
                ],
                return_exceptions=True,
            )

        return results
