import { useEffect, useRef, useState } from 'react';
import ChatMessage from './ChatMessage';
import ChatInput from './ChatInput';
import ToolEventList from './ToolEventList';

export default function ChatArea({ session, messages, sendMessage, isExecuting, toolEvents, progress, onApprove, reportHtml, hasReport, leftCollapsed, rightCollapsed, onToggleLeft, onToggleRight }) {
  const endRef = useRef(null);
  const [reportOpen, setReportOpen] = useState(false);
  const [execExpanded, setExecExpanded] = useState(true);

  // Auto-expand when execution starts
  useEffect(() => {
    if (isExecuting) setExecExpanded(true);
  }, [isExecuting]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, toolEvents, execExpanded]);

  // Close report when session changes away from presentation
  useEffect(() => {
    if (session?.state !== 'presentation') setReportOpen(false);
  }, [session?.state]);

  if (!session) {
    return (
      <main className="main-col">
        {leftCollapsed && (
          <button className="panel-restore-btn restore-left" onClick={onToggleLeft} title="Open sidebar">
            <i className="ti ti-layout-sidebar-left-expand"></i>
          </button>
        )}
        {rightCollapsed && (
          <button className="panel-restore-btn restore-right" onClick={onToggleRight} title="Open panel">
            <i className="ti ti-layout-sidebar-right-expand"></i>
          </button>
        )}
        <div className="chat-empty">
          <i className="ti ti-microscope"></i>
          <h3>Quarry</h3>
          <p>Select a session or create a new one to get started.</p>
        </div>
      </main>
    );
  }

  const phase = session.state || 'planning';
  const pillClass = phase === 'executing' ? 'pill-executing'
    : phase === 'planning' ? 'pill-planning'
    : 'pill-done';
  const dotClass = phase === 'executing' ? 'pdot-executing'
    : phase === 'planning' ? 'pdot-planning'
    : 'pdot-done';
  const phaseLabel = phase === 'presentation' ? 'Complete' : phase.charAt(0).toUpperCase() + phase.slice(1);

  const showReport = phase === 'presentation' && reportHtml;
  const hasExecEvents = toolEvents.length > 0;
  const completedSteps = toolEvents.filter(e => e.status === 'done').length;

  return (
    <main className="main-col">
      <div className="session-header">
        <div className="session-title">{session.title || 'Untitled'}</div>
        <div className={`phase-pill ${pillClass}`}>
          <div className={`pill-dot ${dotClass}`} />
          {phaseLabel}
        </div>
      </div>

      {/* Sidebar/panel re-open buttons (absolute positioned) */}
      {leftCollapsed && (
        <button className="panel-restore-btn restore-left" onClick={onToggleLeft} title="Open sidebar">
          <i className="ti ti-layout-sidebar-left-expand"></i>
        </button>
      )}
      {rightCollapsed && (
        <button className="panel-restore-btn restore-right" onClick={onToggleRight} title="Open panel">
          <i className="ti ti-layout-sidebar-right-expand"></i>
        </button>
      )}

      {/* Report full-view overlay */}
      {reportOpen && showReport && (
        <div className="report-fullview">
          <div className="report-fullview-bar">
            <span><i className="ti ti-file-description"></i> Research Report</span>
            <button className="report-close-btn" onClick={() => setReportOpen(false)}>
              <i className="ti ti-x"></i> Close
            </button>
          </div>
          <div className="report-fullview-body" dangerouslySetInnerHTML={{ __html: reportHtml }} />
        </div>
      )}

      <div className="chat-messages">
        {messages.length === 0 && !isExecuting && !showReport && !hasExecEvents && (
          <div className="chat-empty">
            <i className="ti ti-message"></i>
            <h3>Start a conversation</h3>
            <p>Describe your research topic and the agent will help you build a plan.</p>
          </div>
        )}

        {messages.map((msg, i) => (
          <ChatMessage
            key={i}
            message={msg}
            onApprove={phase === 'planning' ? onApprove : undefined}
          />
        ))}

        {/* Execution log — visible during and after execution */}
        {hasExecEvents && (
          <div className="msg">
            <div className="msg-avatar av-ai">
              <i className="ti ti-brain" style={{ fontSize: '13px' }}></i>
            </div>
            <div className="msg-body">
              {isExecuting ? (
                <>
                  <div className="exec-banner">
                    <div className="exec-banner-icon">
                      <i className="ti ti-loader-2 spin"></i>
                    </div>
                    <div>
                      <div className="exec-banner-title">Executing research plan</div>
                      <div className="exec-banner-sub">Searching, analyzing, and synthesizing sources</div>
                    </div>
                  </div>
                  <div className="exec-log-live">
                    <div className="tool-events">
                      <ToolEventList events={toolEvents} progress={progress} />
                    </div>
                  </div>
                </>
              ) : (
                <div className="exec-log-done">
                  <button className="exec-summary-bar" onClick={() => setExecExpanded(!execExpanded)}>
                    <i className="ti ti-circle-check-filled exec-done-icon"></i>
                    <span>{completedSteps} steps completed</span>
                    <i className={`ti ti-chevron-${execExpanded ? 'up' : 'down'} exec-chevron`}></i>
                  </button>
                  {execExpanded && (
                    <div className="exec-log-expanded">
                      <div className="tool-events">
                        <ToolEventList events={toolEvents} progress={progress} />
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {showReport && (
          <button className="report-toggle" onClick={() => setReportOpen(true)}>
            <i className="ti ti-circle-check-filled"></i>
            Research complete &mdash; View report
            <i className="ti ti-chevron-right report-toggle-arrow"></i>
          </button>
        )}

        <div ref={endRef} />
      </div>

      <ChatInput onSend={sendMessage} disabled={isExecuting} phase={phase} />
    </main>
  );
}
