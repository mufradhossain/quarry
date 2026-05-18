import { useState, useEffect, useCallback } from 'react';
import client from '../api/client';

export default function useChat(sessionId) {
  const [messages, setMessages] = useState([]);

  useEffect(() => {
    if (!sessionId) { setMessages([]); return; }
    client.get(`/api/sessions/${sessionId}/messages`)
      .then(res => {
        setMessages(
          res.data.messages.filter(m => m.role === 'user' || m.role === 'assistant')
        );
      })
      .catch(() => setMessages([]));
  }, [sessionId]);

  const sendMessage = useCallback(async (text) => {
    if (!sessionId || !text.trim()) return null;

    const userMsg = { role: 'user', content: text };
    setMessages(prev => [...prev, userMsg]);

    try {
      const res = await client.post(`/api/sessions/${sessionId}/chat`, { message: text });
      const assistantMsg = { role: 'assistant', content: res.data.reply };
      setMessages(prev => [...prev, assistantMsg]);
      return res.data;
    } catch (err) {
      setMessages(prev => [
        ...prev,
        { role: 'assistant', content: 'Error: Failed to connect to agent.' },
      ]);
      return null;
    }
  }, [sessionId]);

  return { messages, sendMessage };
}
