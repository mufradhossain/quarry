import { useState, useEffect, useCallback } from 'react';
import client from '../api/client';

export default function useSessions() {
  const [sessions, setSessions] = useState([]);

  const load = useCallback(async () => {
    try {
      const res = await client.get('/api/sessions');
      setSessions(res.data.sessions);
    } catch (err) {
      console.error('Failed to load sessions', err);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const create = async (title = 'New Research') => {
    const res = await client.post('/api/sessions', { title });
    await load();
    return res.data;
  };

  const remove = async (id) => {
    await client.delete(`/api/sessions/${id}`);
    await load();
  };

  return { sessions, load, create, remove };
}
