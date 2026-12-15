import { useId, useState } from 'react';
import { currencyNames } from '../lib/currencies';

const currencies = Object.entries(currencyNames);

export default function CurrencyPicker({ value, onChange }: { value?: string; onChange?: (currency: string) => void }) {
  const id = useId();
  const listId = `${id}-options`;
  const [internalCode, setInternalCode] = useState('INR');
  const code = value ?? internalCode;
  const [query, setQuery] = useState<string | null>(null);
  const [active, setActive] = useState(-1);
  const open = query !== null;
  const terms = query?.trim().toLowerCase().split(/\s+/).filter(Boolean) ?? [];
  const options = open ? currencies.filter(([code, name]) =>
    terms.every((term) => `${code} ${name}`.toLowerCase().includes(term))) : [];

  function close() {
    setQuery(null);
    setActive(-1);
  }

  function choose(value: string) {
    if (onChange) onChange(value);
    else setInternalCode(value);
    close();
  }

  return (
    <div className="market-city-field scout-currency">
      <label htmlFor={id}>Currency</label>
      <input
        id={id}
        className="scout-currency-input"
        role="combobox"
        autoComplete="off"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
        value={query ?? code}
        placeholder={code}
        onFocus={() => setQuery('')}
        onClick={() => { if (!open) setQuery(''); }}
        onBlur={close}
        onChange={(event) => { setQuery(event.target.value); setActive(-1); }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && open) {
            event.preventDefault();
            close();
          } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            if (!open) {
              setQuery('');
              return;
            }
            if (!options.length) return;
            const next = event.key === 'ArrowDown'
              ? Math.min(active + 1, options.length - 1)
              : active < 0 ? options.length - 1 : Math.max(active - 1, 0);
            setActive(next);
            document.getElementById(`${listId}-${next}`)?.scrollIntoView({ block: 'nearest' });
          } else if (event.key === 'Enter' && open) {
            event.preventDefault();
            const match = options[active] ?? options.find(([code]) => code.toLowerCase() === query.trim().toLowerCase())
              ?? (options.length === 1 ? options[0] : undefined);
            if (match) choose(match[0]);
          }
        }}
      />
      <input type="hidden" name="currency" value={code} />
      {open && (
        <ul id={listId} className="market-city-list scout-currency-options" role="listbox" aria-label="Currencies">
          {options.map(([value, name], index) => (
            <li
              key={value}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={value === code}
              data-active={index === active || undefined}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => choose(value)}
            >
              <strong>{value}</strong>
              <span>{name}</span>
            </li>
          ))}
          {!options.length && <li role="presentation">No matching currencies</li>}
        </ul>
      )}
    </div>
  );
}
