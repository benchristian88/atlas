"use client";

import { useEffect, useId, useRef, useState } from "react";
import { apiRequest } from "../lib/api";
import { apiUrl, normalizeApiBase } from "../lib/api-url.mjs";
import { Button } from "./button";
import styles from "./asset-icon-picker.module.css";

const providerPath = "/assets/icon-provider";
const apiBase = normalizeApiBase(process.env.NEXT_PUBLIC_API_URL);

export function IconPreview({ icon }) {
  const [status, setStatus] = useState(icon.preview ? "loading" : "unavailable");
  return <div className={styles.preview}>
    <div className={styles.previewImage} aria-busy={status === "loading"}>
      {icon.preview && status !== "unavailable" && <img
        src={apiUrl(`${providerPath}/preview/${encodeURIComponent(icon.id)}`, apiBase)}
        alt=""
        width={72}
        height={72}
        onLoad={() => setStatus("ready")}
        onError={() => setStatus("unavailable")}
      />}
    </div>
    <strong>{icon.name}</strong>
    <small role="status" className="secondary-text">
      {status === "loading" ? "Loading preview…" : status === "unavailable" ? "Preview unavailable. You can still use this icon." : ""}
    </small>
  </div>;
}

export function AssetIconPicker({ onClose, onSelect }) {
  const dialog = useRef(null);
  const searchField = useRef(null);
  const heading = useId();
  const radioGroup = useId();
  const [query, setQuery] = useState("");
  const [results, setResults] = useState(null);
  const [unavailable, setUnavailable] = useState(false);
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    dialog.current.showModal();
    searchField.current.focus();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const matches = await apiRequest(`${providerPath}/search?${new URLSearchParams({ q: query })}`, {
          signal: controller.signal,
          omitContext: true,
          redirectOnUnauthorized: false,
        });
        if (!controller.signal.aborted) {
          if (!Array.isArray(matches)) throw new Error("Invalid icon response");
          setResults(matches);
        }
      } catch {
        if (!controller.signal.aborted) setUnavailable(true);
      }
    }, query ? 180 : 0);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  return <dialog className={`dialog-card ${styles.dialog}`} ref={dialog} aria-labelledby={heading} onClose={onClose}
    onKeyDown={event => {
      if (event.key === "Escape" && !event.nativeEvent.isComposing) {
        event.preventDefault();
        dialog.current.close();
      }
    }}>
    <h2 id={heading}>Find an Asset icon</h2>
    <label className="field">Search icon names
      <input ref={searchField} type="search" value={query} maxLength={96} placeholder="Search names or aliases"
        onChange={event => {
          setQuery(event.target.value);
          setResults(null);
          setUnavailable(false);
          setSelected(null);
        }} />
    </label>
    {unavailable ? <p role="status">The icon index is unavailable. You can enter an icon URL manually.</p>
      : results === null ? <p role="status">Loading icons…</p>
      : results.length === 0 ? <p role="status">No matching icons.</p>
      : <div className={styles.results}>
        <fieldset className={styles.list}>
          <legend className="sr-only">Matching icons</legend>
          {results.map(icon => <label key={icon.id} className={styles.option}>
            <input type="radio" name={radioGroup} checked={selected?.id === icon.id} onChange={() => setSelected(icon)} />
            <span>{icon.name}</span>
          </label>)}
        </fieldset>
        {selected ? <IconPreview key={selected.id} icon={selected} /> : <p className={styles.preview}>Select an icon to preview it.</p>}
      </div>}
    <footer className={styles.footer}>
      <small className="secondary-text">Icons by <a href="https://selfh.st/icons/" target="_blank" rel="noreferrer">selfh.st</a> · CC BY 4.0</small>
      <div className="form-actions">
        <Button variant="secondary" onClick={() => dialog.current.close()}>Cancel</Button>
        <Button variant="primary" disabled={!selected} onClick={() => {
          onSelect(selected.source_url);
          dialog.current.close();
        }}>Use icon</Button>
      </div>
    </footer>
  </dialog>;
}
