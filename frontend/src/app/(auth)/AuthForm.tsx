"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/components/auth";
import { ErrorBox } from "@/components/ui";
import { useAction } from "@/components/useApi";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const { login, register, user, ready } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();

  useEffect(() => { if (ready && user) router.replace("/"); }, [ready, user, router]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    await run(() => (mode === "login" ? login(email, password) : register(email, password)));
  };

  return (
    <div className="auth-page">
      <form className="card auth-card" onSubmit={submit}>
        <h1>{mode === "login" ? "Sign in" : "Create your account"}</h1>
        <p className="muted">
          {mode === "login" ? "Your AI job search assistant." :
            "Agents search, score and prepare applications. Nothing is submitted without your permission."}
        </p>
        <label>Email<input type="email" required autoComplete="email" value={email}
          onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password<input type="password" required minLength={mode === "register" ? 12 : 1}
          autoComplete={mode === "login" ? "current-password" : "new-password"} value={password}
          onChange={(e) => setPassword(e.target.value)} /></label>
        {mode === "register" && <p className="small muted">At least 12 characters.</p>}
        <ErrorBox error={error} />
        <button className="btn btn-primary" disabled={busy}>
          {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
        </button>
        <p className="small">
          {mode === "login" ? <>New here? <Link href="/register">Create an account</Link></> :
            <>Already registered? <Link href="/login">Sign in</Link></>}
        </p>
      </form>
    </div>
  );
}
