import { useState } from 'react';
import OutputsTab from './OutputsTab';
import ProgressTab from './ProgressTab';
import StatsTab from './StatsTab';

export default function RightPanel({ outputs, stats, isExecuting, sessionId, collapsed, onToggle }) {
  const [activeTab, setActiveTab] = useState('outputs');

  return (
    <aside className={`right-panel${collapsed ? ' collapsed' : ''}`}>
      {!collapsed && (
        <>
          <div className="rp-tabs">
            {['outputs', 'progress', 'stats'].map(tab => (
              <button
                key={tab}
                className={`rp-tab ${activeTab === tab ? 'active' : ''}`}
                onClick={() => setActiveTab(tab)}
              >
                {tab.charAt(0).toUpperCase() + tab.slice(1)}
              </button>
            ))}
            <button className="rp-collapse-btn" onClick={onToggle} title="Collapse panel">
              <i className="ti ti-layout-sidebar-right-collapse"></i>
            </button>
          </div>

          <div className="rp-body">
            {activeTab === 'outputs' && (
              <OutputsTab outputs={outputs} sessionId={sessionId} />
            )}
            {activeTab === 'progress' && (
              <ProgressTab stats={stats} isExecuting={isExecuting} />
            )}
            {activeTab === 'stats' && (
              <StatsTab stats={stats} />
            )}
          </div>
        </>
      )}
    </aside>
  );
}
