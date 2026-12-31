import { useEffect, useState } from 'preact/hooks';

const today = () => new Date().toISOString().slice(0, 10);

/** UTC day at the selected release, or the current UTC day even after a suspended tab resumes. */
export function useStatusDay(snapshot?: string | null) {
  const [day, setDay] = useState(today);
  useEffect(() => {
    if (snapshot) return;
    let timer: ReturnType<typeof setTimeout>;
    function refresh() {
      clearTimeout(timer);
      setDay(today());
      timer = setTimeout(refresh, 86400000 - Date.now() % 86400000 + 100);
    }
    refresh();
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('pageshow', refresh);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', refresh);
      window.removeEventListener('pageshow', refresh);
    };
  }, [snapshot]);
  return snapshot ? snapshot.slice(0, 8).replace(/(....)(..)(..)/, '$1-$2-$3') : day;
}
