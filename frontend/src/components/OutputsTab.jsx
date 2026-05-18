export default function OutputsTab({ outputs, sessionId }) {
  const report = outputs?.find(o => o.filename === 'report.md' && o.file_size > 0);

  if (!report) {
    return (
      <div className="rp-empty">
        <i className="ti ti-file-description"></i>
        <p>No report yet</p>
      </div>
    );
  }

  const formatSize = (bytes) => {
    if (!bytes) return '\u2014';
    if (bytes < 1024) return `${bytes} B`;
    return `${(bytes / 1024).toFixed(1)} KB`;
  };

  return (
    <>
      <div className="rp-section">Report</div>
      <div className="output-file">
        <i className="ti ti-markdown of-icon"></i>
        <div className="of-info">
          <div className="of-name">report.md</div>
          <div className="of-meta">{formatSize(report.file_size)}</div>
          <span className="of-status status-ready">ready</span>
        </div>
        <a
          className="of-dl"
          href={`/api/sessions/${sessionId}/outputs/report.md`}
          target="_blank"
          rel="noreferrer"
          title="Download"
        >
          <i className="ti ti-download"></i>
        </a>
      </div>
    </>
  );
}
