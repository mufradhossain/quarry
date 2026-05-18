export default function ProgressTab({ stats, isExecuting }) {
  if (!stats) {
    return (
      <div className="rp-empty">
        <i className="ti ti-chart-bar"></i>
        <p>{isExecuting ? 'Loading progress\u2026' : 'No execution data yet'}</p>
      </div>
    );
  }

  const rounds = stats.rounds || [];
  const pipeline = stats.pipeline || [];
  const maxSearches = Math.max(...rounds.map(r => r.searches), 1);

  const roundLabel = (r) => {
    // Numeric rounds show as R1, R2, etc.
    // Agent IDs like "dag-N1" show as N1
    const val = String(r);
    if (/^\d+$/.test(val)) return `R${val}`;
    const m = val.match(/([A-Za-z]*-?[Nn]?\d+)/);
    return m ? m[1].toUpperCase() : val.slice(0, 6);
  };

  const phaseIcon = (status) => {
    if (status === 'done') return 'ti ti-check';
    if (status === 'active') return 'ti ti-loader-2 spin';
    return 'ti ti-circle';
  };

  const phaseLabel = (name) => {
    return name.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
  };

  return (
    <>
      {rounds.length > 0 && (
        <>
          <div className="rp-section">Search rounds</div>
          <div className="rounds-grid">
            {rounds.map((r, i) => (
              <div key={i} className="round-row">
                <span className="round-label">{roundLabel(r.round)}</span>
                <div className="round-bar">
                  <div
                    className="round-fill"
                    style={{ width: `${(r.searches / maxSearches) * 100}%` }}
                  />
                </div>
                <span className="round-count">{r.searches}</span>
              </div>
            ))}
          </div>
        </>
      )}

      {pipeline.length > 0 && (
        <>
          <div className="rp-hr" />
          <div className="rp-section">Pipeline phases</div>
          <div className="exec-phase-list">
            {pipeline.map((p, i) => (
              <div key={i} className={`exec-phase ${p.status}`}>
                <i className={phaseIcon(p.status)}></i>
                {phaseLabel(p.phase)}
              </div>
            ))}
          </div>
        </>
      )}

      {!rounds.length && !pipeline.length && (
        <div className="rp-empty">
          <i className="ti ti-chart-bar"></i>
          <p>Waiting for execution data</p>
        </div>
      )}
    </>
  );
}
