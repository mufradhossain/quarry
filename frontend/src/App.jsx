import { useState, useEffect, useCallback } from 'react';
import client from './api/client';
import { marked } from 'marked';
import useSessions from './hooks/useSessions';
import useChat from './hooks/useChat';
import useExecution from './hooks/useExecution';
import useSessionStats from './hooks/useSessionStats';
import useSessionOutputs from './hooks/useSessionOutputs';
import usePastEvents from './hooks/usePastEvents';
import Topbar from './components/Topbar';
import Sidebar from './components/Sidebar';
import ChatArea from './components/ChatArea';
import RightPanel from './components/RightPanel';

export default function App() {
  const [currentId, setCurrentId] = useState(null);
  const [session, setSession] = useState(null);
  const [reportHtml, setReportHtml] = useState(null);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [rightCollapsed, setRightCollapsed] = useState(false);
  const { sessions, load: reloadSessions, create, remove } = useSessions();

  // Load session object when selection changes
  useEffect(() => {
    if (!currentId) { setSession(null); setReportHtml(null); return; }
    client.get(`/api/sessions/${currentId}`)
      .then(res => setSession(res.data))
      .catch(() => setSession(null));
  }, [currentId]);

  const { messages, sendMessage } = useChat(currentId);
  const { outputs, refresh: refreshOutputs } = useSessionOutputs(currentId);

  const { toolEvents, progress, isExecuting, startExecution } = useExecution(currentId, {
    onFileCreated: () => { refreshOutputs(); },
    onStateChange: (_from, to) => {
      setSession(prev => prev ? { ...prev, state: to } : prev);
    },
  });

  const { stats } = useSessionStats(currentId, isExecuting);
  const pastEvents = usePastEvents(currentId, session?.state);

  // Live events take priority; past events are fallback for completed sessions
  const displayEvents = toolEvents.length > 0 ? toolEvents : pastEvents;

  // Fetch report when session reaches presentation
  useEffect(() => {
    if (session?.state === 'presentation' && currentId) {
      client.get(`/api/sessions/${currentId}/outputs/report.md`, { responseType: 'text' })
        .then(res => setReportHtml(marked.parse(res.data)))
        .catch(() => setReportHtml(null));
    }
  }, [session?.state, currentId]);

  // Refresh session + outputs when execution finishes
  useEffect(() => {
    if (!isExecuting && currentId) {
      const timer = setTimeout(() => {
        client.get(`/api/sessions/${currentId}`)
          .then(res => setSession(res.data))
          .catch(() => {});
        refreshOutputs();
      }, 2000);
      return () => clearTimeout(timer);
    }
  }, [isExecuting, currentId, refreshOutputs]);

  const selectSession = useCallback((id) => setCurrentId(id), []);

  const handleCreate = async () => {
    const title = prompt('Session title:', 'New Research');
    if (!title) return;
    const s = await create(title);
    setCurrentId(s.id);
  };

  const handleDelete = async (id) => {
    if (!confirm('Delete this session?')) return;
    await remove(id);
    if (currentId === id) {
      setCurrentId(null);
      setSession(null);
      setReportHtml(null);
    }
  };

  const handleRename = useCallback(async (id, newTitle) => {
    try {
      await client.patch(`/api/sessions/${id}`, { title: newTitle });
      if (currentId === id) {
        setSession(prev => prev ? { ...prev, title: newTitle } : prev);
      }
      reloadSessions();
    } catch (e) { /* ignore */ }
  }, [currentId, reloadSessions]);

  const handleApprove = useCallback(async (planText, depth) => {
    try {
      await client.patch(`/api/sessions/${currentId}`, { plan: planText });
    } catch (e) { /* ignore */ }
    setSession(prev => prev ? { ...prev, state: 'executing' } : prev);
    setReportHtml(null);
    startExecution(planText, depth);
  }, [currentId, startExecution]);

  const handleSend = useCallback(async (text) => {
    const result = await sendMessage(text);
    if (result?.state) {
      setSession(prev => prev ? { ...prev, state: result.state } : prev);
    }
  }, [sendMessage]);

  // Check if report.md exists in outputs
  const hasReport = outputs.some(o => o.filename === 'report.md' && o.file_size > 0);

  const gridClass = `app${leftCollapsed ? ' left-collapsed' : ''}${rightCollapsed ? ' right-collapsed' : ''}`;

  return (
    <div className={gridClass}>
      <Topbar session={session} />
      <Sidebar
        sessions={sessions}
        currentId={currentId}
        onSelect={selectSession}
        onCreate={handleCreate}
        onDelete={handleDelete}
        onRename={handleRename}
        collapsed={leftCollapsed}
        onToggle={() => setLeftCollapsed(v => !v)}
      />
      <ChatArea
        session={session}
        messages={messages}
        sendMessage={handleSend}
        isExecuting={isExecuting}
        toolEvents={displayEvents}
        progress={progress}
        onApprove={handleApprove}
        reportHtml={reportHtml}
        hasReport={hasReport}
        leftCollapsed={leftCollapsed}
        rightCollapsed={rightCollapsed}
        onToggleLeft={() => setLeftCollapsed(false)}
        onToggleRight={() => setRightCollapsed(false)}
      />
      <RightPanel
        outputs={outputs}
        stats={stats}
        isExecuting={isExecuting}
        sessionId={currentId}
        collapsed={rightCollapsed}
        onToggle={() => setRightCollapsed(v => !v)}
      />
    </div>
  );
}
