import { marked } from 'marked';
import PlanCard from './PlanCard';

function detectPlan(content) {
  const matches = content.match(/^\d+\.\s+.+$/gm);
  if (matches && matches.length >= 3) {
    return matches.map(m => m.replace(/^\d+\.\s+/, ''));
  }
  return null;
}

export default function ChatMessage({ message, onApprove }) {
  const { role, content } = message;

  if (role === 'user') {
    return (
      <div className="msg msg-user">
        <div className="msg-avatar av-user">U</div>
        <div className="msg-body">
          <div className="msg-label">You</div>
          <div className="msg-bubble msg-bubble-user">{content}</div>
        </div>
      </div>
    );
  }

  // Assistant — check for plan
  const planItems = detectPlan(content);

  if (planItems && onApprove) {
    const lines = content.split('\n');
    const introLines = [];
    for (const line of lines) {
      if (/^\d+\.\s+/.test(line)) break;
      introLines.push(line);
    }
    const intro = introLines.join('\n').trim();

    return (
      <div className="msg msg-ai">
        <div className="msg-avatar av-ai">
          <i className="ti ti-brain" style={{ fontSize: '13px' }}></i>
        </div>
        <div className="msg-body">
          <div className="msg-label">Quarry</div>
          <div className="msg-bubble">
            {intro && <p>{intro}</p>}
            <PlanCard items={planItems} onApprove={onApprove} />
          </div>
        </div>
      </div>
    );
  }

  // Regular assistant message — render as markdown
  const html = marked.parse(content || '', { breaks: true });

  return (
    <div className="msg msg-ai">
      <div className="msg-avatar av-ai">
        <i className="ti ti-brain" style={{ fontSize: '13px' }}></i>
      </div>
      <div className="msg-body">
        <div className="msg-label">Quarry</div>
        <div className="msg-bubble msg-bubble-md" dangerouslySetInnerHTML={{ __html: html }} />
      </div>
    </div>
  );
}
