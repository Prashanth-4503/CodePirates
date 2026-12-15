"use client";

import { ArrowRight, CheckCircle2 } from "lucide-react";
import { useState, type FormEvent } from "react";
import { audiences, sizes } from "../../components/pilot-options";
import { request } from "../../components/types";

export function PilotForm() {
  const [status, setStatus] = useState<"idle" | "sending" | "done">("idle");
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (status !== "idle") return;
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setError("");
    setStatus("sending");
    try {
      const response = await request<{ received: boolean }>("/pilots", { method: "POST", data });
      if (!response.received) throw new Error("Please try again.");
      setStatus("done");
    } catch (failure) {
      setError((failure as Error).message);
      setStatus("idle");
    }
  }

  if (status === "done") return (
    <div className="pilot-confirmation" role="status">
      <CheckCircle2 size={32} />
      <h3>Demo request received</h3>
      <p>Thanks for your interest in ProofLoop. Our team will follow up at your work email to arrange a demo.</p>
    </div>
  );
  return (
    <form className="pilot-form" method="post" onSubmit={submit}>
      <label>Organization
        <input name="organization" autoComplete="organization" minLength={2} maxLength={100} required />
      </label>
      <label>Work email
        <input name="email" type="email" autoComplete="email" maxLength={254} required />
      </label>
      <label>Primary goal
        <select name="audience" required defaultValue="">
          <option value="" disabled>Choose a goal</option>
          {Object.entries(audiences).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
      <label>Group size
        <select name="size_band" required defaultValue="">
          <option value="" disabled>Choose a range</option>
          {sizes.map(size => <option key={size}>{size}</option>)}
        </select>
      </label>
      {error && <p role="alert">{error}</p>}
      <button className="studio-btn accent" type="submit" disabled={status === "sending"}>
        {status === "sending" ? "Sending request…" : "Request a demo"} <ArrowRight size={16} />
      </button>
    </form>
  );
}
