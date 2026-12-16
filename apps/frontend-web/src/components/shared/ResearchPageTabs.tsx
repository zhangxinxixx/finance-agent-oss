import type { KeyboardEvent } from 'react';

export function ResearchPageTabs({ items, value, onChange, label }: {
  items: ReadonlyArray<{ key: string; label: string }>;
  value: string;
  onChange: (key: string) => void;
  label: string;
}) {
  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = event.key === 'ArrowRight' ? (index + 1) % items.length
      : event.key === 'ArrowLeft' ? (index + items.length - 1) % items.length
      : event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    onChange(items[next].key);
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('button')[next]?.focus();
  }
  return <nav className="research-section-tabs" aria-label={label}>
    {items.map((item, index) => <button key={item.key} type="button" aria-current={value === item.key ? 'page' : undefined}
      onClick={() => onChange(item.key)} onKeyDown={event => move(event, index)}>{item.label}</button>)}
  </nav>;
}
