import { useState, useRef, useEffect } from 'react';

export default function ChatInput({ onSend, disabled, phase }) {
  const [text, setText] = useState('');
  const textareaRef = useRef(null);

  // Auto-grow textarea
  useEffect(() => {
    const ta = textareaRef.current;
    if (ta) {
      ta.style.height = 'auto';
      ta.style.height = Math.min(ta.scrollHeight, 100) + 'px';
    }
  }, [text]);

  const handleSend = () => {
    const msg = text.trim();
    if (!msg || disabled) return;
    setText('');
    onSend(msg);
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const getHint = () => {
    if (disabled) return 'Research is running \u00b7 chat unlocks when complete';
    if (phase === 'presentation') return 'Research complete \u00b7 ask follow-up questions';
    return 'Describe your research topic or refine the plan';
  };

  const getPlaceholder = () => {
    if (disabled) return 'Chat is paused during execution\u2026';
    if (phase === 'presentation') return 'Ask a follow-up question\u2026';
    return 'Describe your research topic\u2026';
  };

  return (
    <div className="chat-input-area">
      <div className={`chat-input-box ${disabled ? 'disabled' : ''}`}>
        <textarea
          ref={textareaRef}
          className="chat-textarea"
          placeholder={getPlaceholder()}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          disabled={disabled}
          rows={1}
        />
        <button className="chat-send" onClick={handleSend} disabled={disabled || !text.trim()}>
          <i className="ti ti-arrow-up"></i>
        </button>
      </div>
      <div className="chat-hint">{getHint()}</div>
    </div>
  );
}
