import {useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {Check, ChevronDown} from 'lucide-react';

type Option = {value: string; label: string; description?: string};
type Props = {label: string; value: string; options: Option[]; onChange: (value: string) => void;
  disabled?: boolean; className?: string; children?: ReactNode};

/** Shared monochrome choice: keyboard, type-ahead, outside click and viewport positioning. */
export function Choice({label, value, options, onChange, disabled, className = '', children}: Props) {
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const [position, setPosition] = useState({left: 0, top: 0, width: 240, maxHeight: 320});
  const trigger = useRef<HTMLButtonElement>(null), list = useRef<HTMLDivElement>(null);
  const typeahead = useRef({text: '', time: 0});
  const id = useId();
  const selected = options.findIndex(o => o.value === value);
  const close = (restore = true) => {setOpen(false); if (restore) trigger.current?.focus()};
  const show = (last = false) => {setIndex(last ? options.length - 1 : Math.max(0, selected)); setOpen(true)};
  const choose = (i: number) => {if (!options[i]) return; close(); onChange(options[i].value)};
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const r = trigger.current!.getBoundingClientRect();
      const width = Math.min(Math.max(r.width, 240), innerWidth - 24);
      if (list.current) list.current.style.width = `${width}px`;
      const height = Math.min(320, (list.current?.scrollHeight ?? options.length * 48) + 2);
      const below = innerHeight - r.bottom - 12, above = r.top - 12;
      const up = below < Math.min(height, 180) && above > below;
      const maxHeight = Math.max(80, Math.min(height, up ? above : below));
      setPosition({left: Math.max(12, Math.min(r.left, innerWidth - width - 12)),
        top: up ? r.top - maxHeight - 5 : r.bottom + 5, width, maxHeight});
    };
    place(); list.current?.focus();
    const outside = (e: PointerEvent) => {
      if (!trigger.current?.contains(e.target as Node) && !list.current?.contains(e.target as Node)) close(false);
    };
    const scroll = (e: Event) => {if (!list.current?.contains(e.target as Node)) place()};
    window.addEventListener('resize', place);
    document.addEventListener('scroll', scroll, true);
    document.addEventListener('pointerdown', outside, true);
    return () => {window.removeEventListener('resize', place); document.removeEventListener('scroll', scroll, true); document.removeEventListener('pointerdown', outside, true)};
  }, [open, options.length]);
  useEffect(() => {if (open) list.current?.querySelector(`[data-index="${index}"]`)?.scrollIntoView({block: 'nearest'})}, [index, open]);
  useEffect(() => {if (disabled) setOpen(false)}, [disabled]);
  return <>
    <button ref={trigger} type="button" className={`choice-trigger control ${className}`} aria-label={label}
      disabled={disabled} aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? id : undefined}
      onClick={() => open ? close() : show()}
      onKeyDown={e => {if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {e.preventDefault(); show(e.key === 'ArrowUp')}}}>
      {children ?? <span>{options[selected]?.label || 'Выберите…'}</span>}<ChevronDown size={14}/>
    </button>
    {open && createPortal(<div ref={list} id={id} className="choice-menu" role="listbox" aria-label={label}
      tabIndex={-1} aria-activedescendant={`${id}-${index}`} style={position}
      onKeyDown={e => {
        if (e.key === 'Escape') {e.preventDefault(); e.stopPropagation(); close()}
        else if (e.key === 'Tab') {
          e.preventDefault();
          const focusable = Array.from(document.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),[tabindex="0"]')).filter(el=>el.getClientRects().length&&!list.current?.contains(el));
          const current = focusable.indexOf(trigger.current!);
          close(false); focusable[current + (e.shiftKey ? -1 : 1)]?.focus();
        }
        else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
          e.preventDefault(); setIndex(i => e.key === 'Home' ? 0 : e.key === 'End' ? options.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length);
        } else if (e.key === 'Enter' || e.key === ' ') {e.preventDefault(); choose(index)}
        else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
          const now = Date.now(); typeahead.current.text = (now - typeahead.current.time < 700 ? typeahead.current.text : '') + e.key.toLocaleLowerCase();
          typeahead.current.time = now; const next = options.findIndex(o => o.label.toLocaleLowerCase().startsWith(typeahead.current.text)); if (next >= 0) setIndex(next);
        }
      }}>
      {options.map((o, i) => <div role="option" id={`${id}-${i}`} data-index={i} key={o.value}
        aria-selected={o.value === value} className={`choice-option ${index === i ? 'highlighted' : ''}`}
        onPointerMove={() => setIndex(i)} onClick={() => choose(i)}>
        <span><strong>{o.label}</strong>{o.description && <small>{o.description}</small>}</span>
        {o.value === value && <Check size={14}/>}
      </div>)}
    </div>, document.body)}
  </>;
}
