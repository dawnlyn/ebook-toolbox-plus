import { useCallback, useState } from 'react';

export interface Selection {
  selected: Set<string>;
  toggle: (key: string, next: boolean) => void;
  applyTo: (keys: string[], next: boolean) => void;
  invert: (keys: string[]) => void;
  clear: () => void;
}

export function useSelection(): Selection {
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const toggle = useCallback((key: string, next: boolean) => {
    setSelected((prev) => {
      const clone = new Set(prev);
      if (next) clone.add(key);
      else clone.delete(key);
      return clone;
    });
  }, []);

  const applyTo = useCallback((keys: string[], next: boolean) => {
    setSelected((prev) => {
      const clone = new Set(prev);
      keys.forEach((key) => (next ? clone.add(key) : clone.delete(key)));
      return clone;
    });
  }, []);

  const invert = useCallback((keys: string[]) => {
    setSelected((prev) => {
      const clone = new Set(prev);
      keys.forEach((key) => (clone.has(key) ? clone.delete(key) : clone.add(key)));
      return clone;
    });
  }, []);

  const clear = useCallback(() => setSelected(new Set<string>()), []);

  return { selected, toggle, applyTo, invert, clear };
}
