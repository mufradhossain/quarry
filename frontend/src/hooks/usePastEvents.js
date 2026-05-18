import { useState, useEffect } from 'react';
import client from '../api/client';

export default function usePastEvents(sessionId, sessionState) {
  const [events, setEvents] = useState([]);

  useEffect(() => {
    if (!sessionId || sessionState !== 'presentation') {
      setEvents([]);
      return;
    }
    client.get(`/api/sessions/${sessionId}/events`)
      .then(res => setEvents(res.data.events || []))
      .catch(() => setEvents([]));
  }, [sessionId, sessionState]);

  return events;
}
