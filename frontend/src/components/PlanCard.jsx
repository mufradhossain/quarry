import { useState } from 'react';

export default function PlanCard({ items, onApprove }) {
  const [depth, setDepth] = useState('deep');

  const handleApprove = () => {
    const planText = items.map((item, i) => `${i + 1}. ${item}`).join('\n');
    onApprove(planText, depth);
  };

  return (
    <div className="plan-card">
      <div className="plan-card-header">
        <i className="ti ti-list-check"></i>
        Research plan &middot; {depth}
        <div className="plan-depth-toggle">
          {['quick', 'regular', 'deep'].map(d => (
            <button
              key={d}
              className={`plan-depth-btn ${depth === d ? 'active' : ''}`}
              onClick={() => setDepth(d)}
            >
              {d}
            </button>
          ))}
        </div>
      </div>
      <ol className="plan-ol">
        {items.map((item, i) => <li key={i}>{item}</li>)}
      </ol>
      <div className="plan-actions">
        <button className="plan-btn primary" onClick={handleApprove}>
          Approve &amp; execute
        </button>
        <button className="plan-btn">Suggest changes</button>
      </div>
    </div>
  );
}
