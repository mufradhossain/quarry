export default function StatsTab({ stats }) {
  if (!stats) {
    return (
      <div className="rp-empty">
        <i className="ti ti-chart-dots"></i>
        <p>No stats available yet</p>
      </div>
    );
  }

  const elapsed = stats.elapsed_s != null
    ? stats.elapsed_s >= 60
      ? `${Math.floor(stats.elapsed_s / 60)}m ${Math.round(stats.elapsed_s % 60)}s`
      : `${Math.round(stats.elapsed_s)}s`
    : '\u2014';

  return (
    <>
      <div className="rp-section">Overview</div>
      <div className="metric-grid">
        <div className="metric-card">
          <div className="mc-label">Searches</div>
          <div className="mc-val">{stats.total_searches ?? 0}</div>
          <div className="mc-sub">{stats.rounds?.length ? `${stats.rounds.length} rounds` : '—'}</div>
        </div>
        <div className="metric-card">
          <div className="mc-label">Sources</div>
          <div className="mc-val">{stats.sources_collected ?? 0}</div>
          <div className="mc-sub">collected</div>
        </div>
        <div className="metric-card">
          <div className="mc-label">Elapsed</div>
          <div className="mc-val">{elapsed}</div>
          <div className="mc-sub">{stats.state === 'executing' ? 'running' : 'done'}</div>
        </div>
        <div className="metric-card">
          <div className="mc-label">Errors</div>
          <div className="mc-val">{stats.errors ?? 0}</div>
          <div className="mc-sub">{(stats.errors ?? 0) === 0 ? 'clean run' : 'issues found'}</div>
        </div>
      </div>

      {stats.total_subagents > 0 && (
        <>
          <div className="rp-hr" />
          <div className="rp-section">Sub-agents</div>
          <div className="stat-row">
            <span className="stat-label"><i className="ti ti-robot"></i> Total sub-agents</span>
            <span className="stat-val">{stats.total_subagents}</span>
          </div>
        </>
      )}

      {stats.audit_score != null && (
        <>
          <div className="rp-hr" />
          <div className="rp-section">Quality</div>
          <div className="stat-row">
            <span className="stat-label"><i className="ti ti-star"></i> Audit score</span>
            <span className="stat-val">{stats.audit_score}/100</span>
          </div>
        </>
      )}
    </>
  );
}
