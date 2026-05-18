import { useState, useEffect, useCallback } from 'react';
import client from '../api/client';

export default function useSessionOutputs(sessionId) {
  const [outputs, setOutputs] = useState([]);

  const refresh = useCallback(async () => {
    if (!sessionId) { setOutputs([]); return; }
    try {
      const res = await client.get(`/api/sessions/${sessionId}/outputs`);
      setOutputs(res.data.outputs);
    } catch (e) {
      // ignore
    }
  }, [sessionId]);

  useEffect(() => { refresh(); }, [refresh]);

  return { outputs, refresh };
}
