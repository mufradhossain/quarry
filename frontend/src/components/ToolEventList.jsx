export default function ToolEventList({ events, progress }) {
  const maxSearches = progress.total || 100;
  const pct = maxSearches > 0 ? Math.min((progress.current / maxSearches) * 100, 100) : 0;

  return (
    <>
      {events.map(ev => (
        <div key={ev.id} className={`tool-event ${ev.status === 'live' ? 'te-live' : ev.status === 'error' ? 'te-live' : 'te-done'}`}>
          <i className={
            ev.status === 'live'
              ? 'ti ti-loader-2 spin'
              : ev.status === 'error'
                ? 'ti ti-alert-circle'
                : 'ti ti-circle-check-filled'
          } />
          <span>
            {ev.query
              ? <><span style={{ marginRight: 4 }}>{ev.text}</span><span className="te-query">{ev.query}</span></>
              : ev.text
            }
          </span>
          <span className="te-dur">{ev.status === 'live' ? 'live' : ev.duration}</span>
        </div>
      ))}

      {progress.round > 0 && (
        <div className="prog-wrap">
          <div className="prog-track">
            <div className="prog-fill" style={{ width: `${pct}%` }} />
          </div>
          <div className="prog-label">
            {progress.current} / {maxSearches} searches &nbsp;&middot;&nbsp; round {progress.round} of {progress.roundTotal || '?'}
          </div>
        </div>
      )}
    </>
  );
}
