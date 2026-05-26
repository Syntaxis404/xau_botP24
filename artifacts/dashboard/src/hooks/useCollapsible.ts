import { useState, useCallback } from 'react';

const PREFIX = 'bot_panel_';

export function useCollapsible(key: string, defaultOpen = true) {
  const storageKey = PREFIX + key;

  const [isOpen, setIsOpen] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem(storageKey);
      return stored !== null ? (JSON.parse(stored) as boolean) : defaultOpen;
    } catch {
      return defaultOpen;
    }
  });

  const toggle = useCallback(() => {
    setIsOpen(prev => {
      const next = !prev;
      try { localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* noop */ }
      return next;
    });
  }, [storageKey]);

  return { isOpen, toggle };
}
