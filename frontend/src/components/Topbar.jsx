export default function Topbar({ session }) {
  return (
    <header className="topbar">
      <div className="topbar-brand">
        <div className="brand-icon"><i className="ti ti-microscope"></i></div>
        Quarry
      </div>
      <div className="topbar-divider" />
      <span className="topbar-session-name">
        {session ? session.title || 'Untitled' : 'No session selected'}
      </span>
      <div className="topbar-spacer" />
    </header>
  );
}
