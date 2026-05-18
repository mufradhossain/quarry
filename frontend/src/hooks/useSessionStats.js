import { useState, useEffect, useRef, useCallback } from 'react';
import client from '../api/client';

export default function useSessionStats(sessionId, isExecuting) {
  const [stats, setStats] = useState(null);
  const intervalRef = useRef(null);

  const fetchStats = useCallback(async () => {
    if (!sessionId) return;
    try {
      const res = await client.get(`/api/sessions/${sessionId}/stats`);
      setStats(res.data);
    } catch (e) {
      // ignore
    }
  }, [sessionId]);

  useEffect(() => {
    if (!sessionId) { setStats(null); return; }
    fetchStats();

    if (isExecuting) {
      intervalRef.current = setInterval(fetchStats, 5000);
    }

    return () => {
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [sessionId, isExecuting, fetchStats]);

  // Fetch one final time after execution ends (with delay to let backend finish writing)
  useEffect(() => {
    if (!isExecuting && sessionId) {
      const timer = setTimeout(fetchStats, 1500);
      return () => clearTimeout(timer);
    }
  }, [isExecuting, sessionId, fetchStats]);

  return { stats, fetchStats };
}
