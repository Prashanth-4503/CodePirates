"use client";

import { useEffect, useState } from "react";
import { KeyRound, Cpu } from "lucide-react";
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
  const [busy, wait] = useState(false);
  function load(data: Config) {
    setConfig(data);
    choose(data.model);
    change("");
  }
  useEffect(() => { request<Config>(path).then(load).catch(e => fail(e.message)); }, []);
  async function apply(action: "reset" | "check" | "save") {
    if (!config || busy) return;
    if (action === "reset" && !window.confirm("Remove this workspace key and restore platform defaults? Active attempts using this key will lose access.")) return;
    wait(true);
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
    finally { wait(false); }
  }
  return <>
    <div className="dash-heading"><div><h1>AI settings</h1>
      <p>Choose the Groq model for challenge drafts and new workspace attempts.</p>
    </div></div>
    <ErrorBox error={error} />
    {!config ? !error && <DoodleLoading label="Loading AI settings…" /> :
    <div className="team-grid">
      <section className="dash-card">
        <div className="dash-card-title"><h2>Model &amp; access</h2><Cpu size={20}/></div>
        <fieldset disabled={busy} className="model-form" onChange={() => { notify(""); fail(""); }}>
          <label>Generation model<select value={model} onChange={e => choose(e.target.value)}>
            {config.models.map(m => <option key={m} value={m}>{m}</option>)}
          </select></label>
          <label>{config.suffix ? "Replace workspace key" : "Use your own Groq key"}
            <input type="password" autoComplete="new-password" maxLength={204} placeholder={config.suffix ? "Keep •••• " + config.suffix : "Optional · gsk_…"} value={key} onChange={e => change(e.target.value)} />
          </label>
          <small>Keys are encrypted on the server. Checking access requests the model list without sending candidate data.</small>
          <div>
            <button className="studio-btn quiet" onClick={() => apply("check")}>Check access</button>
            <button className="studio-btn dark" onClick={() => apply("save")}>{busy ? "Working…" : "Verify & save"}</button>
          </div>
          <span role="status">{notice}</span>
        </fieldset>
      </section>
      <section className="dash-card model-info">
        <div className="dash-card-title"><h2>Current connection</h2><KeyRound size={19}/></div>
        <strong>{config.configured ? config.suffix ? "Workspace key · •••• " + config.suffix : "Platform key" : "Key required"}</strong>
        <p>{config.model}</p>
        {!!config.updated && <small>Updated {new Date(config.updated * 1000).toLocaleString()}</small>}
        <hr />
        <p>Attempts keep the model and key source they started with. Key replacements take effect immediately. Avoid changes during an event.</p>
        <p>Quota and charges apply to the selected Groq account. Laya runs separately and never uses this key.</p>
        <a href="https://console.groq.com/settings/limits" target="_blank" rel="noreferrer" className="table-link">View Groq limits ↗</a>
        {!!config.revision && <p><button className="table-link" disabled={busy} onClick={() => apply("reset")}>Restore platform defaults</button></p>}
      </section>
    </div>}
  </>;
}
