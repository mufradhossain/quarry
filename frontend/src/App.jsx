import React, { useState, useEffect, useRef } from 'react';
import axios from 'axios';
import { marked } from 'marked';
import { 
  Plus, 
  Search, 
  Send, 
  X, 
  Trash2, 
  Zap, 
  Activity, 
  FileText, 
  ChevronRight,
  Loader2,
  Clock
} from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';

import './styles/variables.css';
import './App.css';

const API_BASE = 'http://localhost:8000';

function App() {
  const [sessions, setSessions] = useState([]);
  const [currentSessId, setCurrentSessId] = useState(null);
  const [session, setSession] = useState(null);
  const [messages, setMessages] = useState([]);
  const [plan, setPlan] = useState('');
  const [input, setInput] = useState('');
  const [depth, setDepth] = useState('deep');
  const [isExecuting, setIsExecuting] = useState(false);
  const [stats, setStats] = useState({ searches: 0, rounds: '-', files: 0, time: '0s' });
  const [showOutput, setShowOutput] = useState(false);
  const [outputs, setOutputs] = useState([]);
  const [report, setReport] = useState(null);
  const [startTime, setStartTime] = useState(null);

  const chatEndRef = useRef(null);

  // -- Initial Load --
  useEffect(() => {
    loadSessions();
  }, []);

  // -- Auto-scroll chat --
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  // -- Timer Effect --
  useEffect(() => {
    let interval;
    if (isExecuting && startTime) {
      interval = setInterval(() => {
        const elapsed = Math.floor((Date.now() - startTime) / 1000);
        const mins = Math.floor(elapsed / 60);
        const secs = elapsed % 60;
        setStats(prev => ({ ...prev, time: `${mins}m ${secs}s` }));
      }, 1000);
    }
    return () => clearInterval(interval);
  }, [isExecuting, startTime]);

  const loadSessions = async () => {
    try {
      const res = await axios.get(`${API_BASE}/api/sessions`);
      setSessions(res.data.sessions.reverse());
    } catch (err) {
      console.error('Failed to load sessions', err);
    }
  };

  const selectSession = async (id) => {
    setCurrentSessId(id);
    setIsExecuting(false);
    try {
      const res = await axios.get(`${API_BASE}/api/sessions/${id}`);
      setSession(res.data);
      
      const msgRes = await axios.get(`${API_BASE}/api/sessions/${id}/messages`);
      setMessages(msgRes.data.messages.filter(m => m.role === 'user' || m.role === 'assistant'));
      
      loadOutputs(id);
      setStats({ searches: 0, rounds: '-', files: 0, time: '0s' });
    } catch (err) {
      console.error('Failed to load session details', err);
    }
  };

  const createSession = async () => {
    const title = prompt('Session title:', 'New Research');
    if (!title) return;
    try {
      const res = await axios.post(`${API_BASE}/api/sessions`, { title });
      await loadSessions();
      selectSession(res.data.id);
    } catch (err) {
      alert('Failed to create session');
    }
  };

  const deleteSession = async (id, e) => {
    e.stopPropagation();
    if (!confirm('Delete this session?')) return;
    try {
      await axios.delete(`${API_BASE}/api/sessions/${id}`);
      if (currentSessId === id) {
        setSession(null);
        setCurrentSessId(null);
        setMessages([]);
      }
      loadSessions();
    } catch (err) {
      alert('Failed to delete session');
    }
  };

  const loadOutputs = async (id) => {
    try {
      const res = await axios.get(`${API_BASE}/api/sessions/${id}/outputs`);
      setOutputs(res.data.outputs);
      if (res.data.outputs.length > 0) setShowOutput(true);
      
      const reportFile = res.data.outputs.find(o => o.filename === 'report.md');
      if (reportFile) {
        const reportRes = await axios.get(`${API_BASE}/api/sessions/${id}/outputs/report.md`);
        setReport(reportRes.data);
      } else {
        setReport(null);
      }
    } catch (err) {
      console.error('Failed to load outputs', err);
    }
  };

  const sendMessage = async () => {
    const msg = input.trim();
    if (!msg || !currentSessId || isExecuting) return;
    
    setInput('');
    setMessages(prev => [...prev, { role: 'user', content: msg }]);
    
    try {
      const res = await axios.post(`${API_BASE}/api/sessions/${currentSessId}/chat`, { message: msg });
      setMessages(prev => [...prev, { role: 'assistant', content: res.data.reply }]);
      setSession(prev => ({ ...prev, state: res.data.state }));
    } catch (err) {
      setMessages(prev => [...prev, { role: 'assistant', content: 'Error: Failed to connect to agent.' }]);
    }
  };

  const executeResearch = async () => {
    if (!currentSessId || isExecuting || !plan.trim()) return;
    
    setIsExecuting(true);
    setStartTime(Date.now());
    setMessages([]);
    setStats({ searches: 0, rounds: '-', files: 0, time: '0s' });
    
    try {
      const response = await fetch(`${API_BASE}/api/sessions/${currentSessId}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ plan, depth }),
      });

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      let currentEvent = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;
          
          if (trimmed.startsWith('event: ')) {
            currentEvent = trimmed.slice(7);
          } else if (trimmed.startsWith('data: ')) {
            try {
              const dataStr = trimmed.slice(6);
              const data = JSON.parse(dataStr);
              handleEvent({ event: currentEvent, data });
            } catch (e) { 
              console.error('SSE parse error', e, trimmed);
            }
          }
        }
      }
    } catch (err) {
      console.error('Execution failed', err);
    } finally {
      setIsExecuting(false);
      loadOutputs(currentSessId);
    }
  };

  const handleEvent = (event) => {
    const type = event.event;
    const data = event.data;

    if (type === 'text') {
      const content = data.content || '';
      // Update rounds stat
      const roundMatch = content.match(/round (\d+)\/(\d+)/i);
      if (roundMatch) setStats(prev => ({ ...prev, rounds: `${roundMatch[1]}/${roundMatch[2]}` }));
      
      // Update search count
      const searchMatch = content.match(/Total: (\d+) searches/);
      if (searchMatch) setStats(prev => ({ ...prev, searches: parseInt(searchMatch[1]) }));
    } else if (type === 'file_created') {
      setStats(prev => ({ ...prev, files: prev.files + 1 }));
      if (data.filename === 'report.md') loadOutputs(currentSessId);
    } else if (type === 'state_change') {
      setSession(prev => ({ ...prev, state: data.to }));
    }
  };

  return (
    <div className="app-container">
      {/* Sidebar */}
      <aside className="sidebar glass">
        <div className="sidebar-header">
          <h2 className="gradient-text">Research Agent</h2>
          <button className="btn-new" onClick={createSession}><Plus size={18} /> New Session</button>
        </div>
        <div className="session-list">
          {sessions.map(s => (
            <div 
              key={s.id} 
              className={`session-item ${currentSessId === s.id ? 'active' : ''}`}
              onClick={() => selectSession(s.id)}
            >
              <div className="session-info">
                <span className="session-title">{s.title || 'Untitled'}</span>
                <span className="session-id">{s.id}</span>
              </div>
              <button className="btn-del" onClick={(e) => deleteSession(s.id, e)}><Trash2 size={14} /></button>
            </div>
          ))}
        </div>
      </aside>

      {/* Main Content */}
      <main className="main-content">
        <header className="main-header glass">
          <div className="header-left">
            {session && (
              <>
                <div className={`state-badge state-${session.state}`}>{session.state}</div>
                <span className="current-title">{session.title}</span>
              </>
            )}
          </div>
          <div className="depth-toggle glass">
            {['quick', 'regular', 'deep'].map(d => (
              <button 
                key={d} 
                className={depth === d ? 'active' : ''} 
                onClick={() => setDepth(d)}
              >
                {d === 'quick' && <Zap size={14} />}
                {d === 'regular' && <Activity size={14} />}
                {d === 'deep' && <Search size={14} />}
                {d.charAt(0).toUpperCase() + d.slice(1)}
              </button>
            ))}
          </div>
        </header>

        <div className="content-area">
          <AnimatePresence>
            {session && session.state !== 'executing' && (
              <motion.div 
                initial={{ opacity: 0, y: -20 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -20 }}
                className="plan-input-container glass"
              >
                <textarea 
                  placeholder="Enter your research plan or prompt..." 
                  value={plan}
                  onChange={(e) => setPlan(e.target.value)}
                />
                <div className="plan-actions">
                  <button 
                    className="btn-primary" 
                    onClick={executeResearch}
                    disabled={!plan.trim() || isExecuting}
                  >
                    {isExecuting ? <Loader2 className="animate-spin" /> : 'Execute Research'}
                  </button>
                  <button className="btn-ghost" onClick={() => { setInput(plan); sendMessage(); }}>
                    Send to Chat
                  </button>
                  <span className="depth-info">
                    {depth === 'quick' ? '20 searches · Fast' : depth === 'regular' ? '100 searches · Balanced' : '250 searches · Deep'}
                  </span>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          <div className="chat-area">
            {messages.length === 0 && !isExecuting && (
              <div className="empty-state">
                <Search size={48} className="muted-icon" />
                <h3>No messages yet</h3>
                <p>Propose a plan above or start chatting to define your research.</p>
              </div>
            )}
            
            {messages.map((m, i) => (
              <div key={i} className={`message ${m.role}`}>
                <div className="message-content">{m.content}</div>
              </div>
            ))}
            
            {isExecuting && (
              <div className="execution-status">
                <Loader2 className="animate-spin" />
                <span>Researching... check the stats bar for progress.</span>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>
        </div>

        <footer className="stats-bar glass">
          <div className="stat"><Search size={14} /> {stats.searches} searches</div>
          <div className="stat"><Activity size={14} /> Round {stats.rounds}</div>
          <div className="stat"><FileText size={14} /> {stats.files} files</div>
          <div className="stat"><Clock size={14} /> {stats.time}</div>
        </footer>

        <div className="input-bar glass">
          <input 
            placeholder="Type a message..." 
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && sendMessage()}
            disabled={isExecuting}
          />
          <button className="btn-send" onClick={sendMessage} disabled={!input.trim() || isExecuting}>
            <Send size={18} />
          </button>
        </div>
      </main>

      {/* Output Panel */}
      <AnimatePresence>
        {showOutput && (
          <motion.aside 
            initial={{ x: '100%' }}
            animate={{ x: 0 }}
            exit={{ x: '100%' }}
            className="output-panel glass"
          >
            <div className="output-header">
              <h3>Output Files</h3>
              <button className="btn-close" onClick={() => setShowOutput(false)}><X size={20} /></button>
            </div>
            <div className="file-list">
              {outputs.map(o => (
                <div key={o.id} className="file-item">
                  <FileText size={16} />
                  <a href={`${API_BASE}/api/sessions/${currentSessId}/outputs/${o.filename}`} target="_blank" rel="noreferrer">
                    {o.filename}
                  </a>
                  <span className="file-size">{(o.file_size / 1024).toFixed(1)} KB</span>
                </div>
              ))}
            </div>
            <div className="report-view">
              {report ? (
                <div dangerouslySetInnerHTML={{ __html: marked.parse(report) }} />
              ) : (
                <div className="empty-report">
                  <p>Generating report...</p>
                </div>
              )}
            </div>
          </motion.aside>
        )}
      </AnimatePresence>
    </div>
  );
}

export default App;
