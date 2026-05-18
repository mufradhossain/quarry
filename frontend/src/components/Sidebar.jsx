import { useState } from 'react';

export default function Sidebar({ sessions, currentId, onSelect, onCreate, onDelete, onRename, collapsed, onToggle }) {
  const [editingId, setEditingId] = useState(null);
  const [editVal, setEditVal] = useState('');

  const phaseDot = (state) => {
    if (state === 'executing') return 'dot-executing';
    if (state === 'planning') return 'dot-planning';
    return 'dot-done';
  };

  const startRename = (s) => {
    setEditingId(s.id);
    setEditVal(s.title || 'Untitled');
  };

  const commitRename = () => {
    if (editingId && editVal.trim()) {
      onRename?.(editingId, editVal.trim());
    }
    setEditingId(null);
  };

  const handleRenameKey = (e) => {
    if (e.key === 'Enter') commitRename();
    if (e.key === 'Escape') setEditingId(null);
  };

  return (
    <nav className={`sidebar${collapsed ? ' collapsed' : ''}`}>
      {!collapsed && (
        <>
          <div className="sidebar-header">
            <button className="sidebar-new" onClick={() => onCreate()}>
              <i className="ti ti-plus"></i> New session
            </button>
            <button className="sidebar-collapse-btn" onClick={onToggle} title="Collapse sidebar">
              <i className="ti ti-layout-sidebar-left-collapse"></i>
            </button>
          </div>

          <div className="sidebar-section-label">Recent</div>

          <div className="sidebar-scroll">
            {sessions.map(s => (
              <div
                key={s.id}
                className={`sidebar-item ${currentId === s.id ? 'active' : ''}`}
                onClick={() => editingId !== s.id && onSelect(s.id)}
                onDoubleClick={(e) => { e.stopPropagation(); startRename(s); }}
              >
                <i className="ti ti-file-description si-icon"></i>
                {editingId === s.id ? (
                  <input
                    className="si-rename"
                    value={editVal}
                    onChange={(e) => setEditVal(e.target.value)}
                    onBlur={commitRename}
                    onKeyDown={handleRenameKey}
                    onClick={(e) => e.stopPropagation()}
                    autoFocus
                  />
                ) : (
                  <span className="si-title" title="Double-click to rename">{s.title || 'Untitled'}</span>
                )}
                <span className={`phase-dot ${phaseDot(s.state)}`} />
                <button
                  className="si-delete"
                  onClick={(e) => { e.stopPropagation(); onDelete(s.id); }}
                  title="Delete session"
                >
                  <i className="ti ti-trash"></i>
                </button>
              </div>
            ))}
          </div>
        </>
      )}
    </nav>
  );
}
