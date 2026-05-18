import { useState, useCallback, useRef } from 'react';

export default function useExecution(sessionId, { onFileCreated, onStateChange } = {}) {
  const [toolEvents, setToolEvents] = useState([]);
  const [progress, setProgress] = useState({ current: 0, total: 0, round: 0, roundTotal: 0 });
  const [isExecuting, setIsExecuting] = useState(false);
  const onCompleteRef = useRef(null);
  const cbRef = useRef({ onFileCreated, onStateChange });
  cbRef.current = { onFileCreated, onStateChange };

  const startExecution = useCallback(async (plan, depth, onComplete) => {
    if (!sessionId || !plan) return;

    onCompleteRef.current = onComplete;
    setIsExecuting(true);
    setToolEvents([]);
    setProgress({ current: 0, total: 0, round: 0, roundTotal: 0 });

    try {
      const response = await fetch(`/api/sessions/${sessionId}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ plan, depth }),
      });

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let currentEvent = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;

          if (trimmed.startsWith('event: ')) {
            currentEvent = trimmed.slice(7);
          } else if (trimmed.startsWith('data: ')) {
            try {
              const data = JSON.parse(trimmed.slice(6));
              handleSSEEvent(currentEvent, data);
            } catch (e) {
              // ignore parse errors
            }
          }
        }
      }
    } catch (err) {
      console.error('Execution failed', err);
    } finally {
      setIsExecuting(false);
      onCompleteRef.current?.();
    }
  }, [sessionId]);

  const handleSSEEvent = (type, data) => {
    switch (type) {
      case 'tool_call':
        setToolEvents(prev => [
          ...prev,
          {
            id: Date.now() + Math.random(),
            status: 'live',
            text: data.tool || 'Tool call',
            query: data.args?.query || '',
            duration: '',
          },
        ]);
        break;

      case 'tool_result':
        setToolEvents(prev => {
          const updated = [...prev];
          for (let i = updated.length - 1; i >= 0; i--) {
            if (updated[i].status === 'live') {
              updated[i] = {
                ...updated[i],
                status: 'done',
                duration: data.duration_ms
                  ? `${(data.duration_ms / 1000).toFixed(1)}s`
                  : '',
              };
              break;
            }
          }
          return updated;
        });
        break;

      case 'text': {
        const content = data.content || '';

        // Detect round progress: "Research round 3/15 (62/60 searches)"
        const roundMatch = content.match(/round\s+(\d+)\s*\/\s*(\d+)/i);
        if (roundMatch) {
          setProgress(prev => ({
            ...prev,
            round: parseInt(roundMatch[1]),
            roundTotal: parseInt(roundMatch[2]),
          }));
        }
        // Detect search progress: "(5/60 searches)" or "5/60 searches"
        const searchMatch = content.match(/\((\d+)\s*\/\s*(\d+)\s*searches\)/i)
          || content.match(/(\d+)\s*\/\s*(\d+)\s*searches/i);
        if (searchMatch) {
          setProgress(prev => ({
            ...prev,
            current: parseInt(searchMatch[1]),
            total: parseInt(searchMatch[2]),
          }));
        }

        // Show all meaningful text events (skip very short or decorative lines)
        const isStatusUpdate = content.length > 15 && (
          content.toLowerCase().includes('complete') ||
          content.toLowerCase().includes('round') ||
          content.toLowerCase().includes('queries') ||
          content.toLowerCase().includes('phase') ||
          content.toLowerCase().includes('draft') ||
          content.toLowerCase().includes('audit') ||
          content.toLowerCase().includes('citation') ||
          content.toLowerCase().includes('report') ||
          content.toLowerCase().includes('synthesis') ||
          content.toLowerCase().includes('depth') ||
          content.toLowerCase().includes('outline') ||
          content.toLowerCase().includes('gaps') ||
          content.toLowerCase().includes('dedup')
        );
        if (isStatusUpdate) {
          // Clean up display text: strip decorative separators
          const display = content
            .replace(/={20,}/g, '')
            .replace(/\n{2,}/g, ' — ')
            .trim();
          if (display) {
            setToolEvents(prev => [
              ...prev,
              {
                id: Date.now() + Math.random(),
                status: 'done',
                text: display,
                query: '',
                duration: '',
              },
            ]);
          }
        }
        break;
      }

      case 'progress':
        // Backend sends: {step, max_steps}
        setProgress(prev => ({
          current: data.step ?? prev.current,
          total: data.max_steps ?? prev.total,
          round: data.round ?? prev.round,
          roundTotal: data.round_total ?? prev.roundTotal,
        }));
        break;

      case 'file_created':
        cbRef.current.onFileCreated?.(data.filename);
        setToolEvents(prev => [
          ...prev,
          {
            id: Date.now() + Math.random(),
            status: 'done',
            text: `File created: ${data.filename}`,
            query: '',
            duration: '',
          },
        ]);
        break;

      case 'state_change':
        cbRef.current.onStateChange?.(data.from, data.to);
        break;

      case 'error':
        // Silently ignore errors on frontend
        break;

      case 'done': {
        const summary = data.summary || data.content || '';
        setToolEvents(prev => [
          ...prev,
          {
            id: Date.now() + Math.random(),
            status: 'done',
            text: summary || 'Research execution complete',
            query: '',
            duration: '',
          },
        ]);
        break;
      }

      default:
        break;
    }
  };

  return { toolEvents, progress, isExecuting, startExecution };
}
