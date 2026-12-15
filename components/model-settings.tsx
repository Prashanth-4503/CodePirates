"use client";

import { useEffect, useState } from "react";
import { KeyRound, Cpu, ExternalLink, LockKeyhole } from "lucide-react";
import { request } from "./types";
import { ErrorBox } from "./ui";
import { DoodleLoading } from "./doodle-loading";

type Config = {model: string; models: string[]; suffix: string; revision: number; configured: boolean; updated: number};
const path = "/admin/models";

export function ModelSettings() {
  const [config, setConfig] = useState<Config>();
  const [model, choose] = useState("");
  const [key, change] = useState("");
  const [error, fail] = useState("");
  const [notice, notify] = useState("");
  const [pending, setPending] = useState<"check" | "save" | "reset">();
  const busy = !!pending;
  function load(data: Config) {
    setConfig(data);
    choose(data.model);
    change("");
  }
  useEffect(() => { request<Config>(path).then(load).catch(e => fail(e.message)); }, []);
  async function apply(action: "reset" | "check" | "save") {
    if (!config || busy) return;
    if (action === "reset" && !window.confirm("Remove this workspace key and restore platform defaults? Active attempts using this key will lose access.")) return;
    setPending(action);
    fail("");
    notify("");
    try {
      const result = await request<Config>(path, {method: "PUT", data: {
        action, model, revision: config.revision, key: action === "reset" ? "" : key.trim(),
      }});
      if (action !== "check") load(result);
      notify(action === "check" ? "Groq lists this model for the selected key. Nothing was saved." :
        action === "save" ? "Workspace settings saved." : "Platform defaults restored.");
    } catch (e) { fail((e as Error).message); }
    finally { setPending(undefined); }
  }
  return <>
    <div className="dash-heading"><div><h1>AI settings</h1>
      <p>Choose the Groq model for challenge drafts and new workspace attempts.</p>
    </div></div>
    <ErrorBox error={error} />
    {!config ? !error && <DoodleLoading label="Loading AI settings…" /> :
    <div className="model-settings">
      <section className="dash-card">
        <div className="dash-card-title">
          <h2><Cpu size={18} />Model &amp; access</h2>
        </div>
        <fieldset disabled={busy} className="model-form" onChange={() => { notify(""); fail(""); }}>
          <label>Generation model
            <select value={model} onChange={e => choose(e.target.value)}>
              {config.models.map(m => <option key={m} value={m}>{m}</option>)}
            </select>
          </label>
          <label>{config.suffix ? "Replace workspace key" : "Groq API key"}
            <input type="password" autoComplete="new-password" maxLength={204}
              placeholder={config.suffix ? "Blank keeps current key" : config.configured ? "Blank uses platform key" : "Enter your Groq API key"}
              value={key} onChange={e => change(e.target.value)} />
          </label>
          <small><LockKeyhole size={15} />Keys are encrypted on the server. Access checks only request the model list from Groq.</small>
          {notice && <p role="status">{notice}</p>}
          <div className="model-actions">
            <button className="studio-btn quiet" onClick={() => apply("check")}>
              {pending === "check" ? "Checking…" : "Check access"}
            </button>
            <button className="studio-btn accent" onClick={() => apply("save")}>
              {pending === "save" ? "Saving…" : "Verify & save"}
            </button>
          </div>
        </fieldset>
      </section>
      <section className="dash-card">
        <div className="dash-card-title">
          <h2><KeyRound size={18} />Current connection</h2>
        </div>
        <div className="model-info">
          <dl>
            <div><dt>Provider</dt><dd>Groq</dd></div>
            <div><dt>Model</dt><dd>{config.model}</dd></div>
            <div><dt>API key</dt><dd>{config.configured ? config.suffix ? "Workspace · •••• " + config.suffix : "Platform key" : "Key required"}</dd></div>
            {!!config.updated && <div><dt>Updated</dt><dd>{new Date(config.updated * 1000).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"})}</dd></div>}
          </dl>
          <p>Active attempts keep their model and key source. Replacing a key takes effect immediately.</p>
          <p>Groq quotas and charges apply to the selected account. Laya runs separately.</p>
          <a href="https://console.groq.com/settings/limits" target="_blank" rel="noreferrer" className="table-link">
            View Groq limits <ExternalLink size={14} />
          </a>
        </div>
      </section>
      {!!config.revision && <div className="model-reset">
        <div><strong>Workspace defaults</strong>
          <p>Restoring defaults removes the workspace key and can interrupt active attempts.</p>
        </div>
        <button className="studio-btn quiet" disabled={busy} onClick={() => apply("reset")}>
          {pending === "reset" ? "Restoring…" : "Restore platform defaults"}
        </button>
      </div>}
    </div>}
  </>;
}
