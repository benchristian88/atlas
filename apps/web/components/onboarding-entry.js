"use client";

import { useEffect, useRef, useState } from "react";
import { apiRequest } from "../lib/api";
import { canContinueSetup, dashboardOnboardingEntry, onboardingPath, PROFILES, STAGES } from "../lib/onboarding.mjs";
import { useAuth } from "./auth-context";
import { Button } from "./button";
import { NavigationIcon } from "./navigation-icon.mjs";
import { PageHeader } from "./page-header";
import { Surface } from "./section";
import styles from "./onboarding.module.css";

const request = (path, options) => apiRequest(path, { ...options, omitContext: true, cache: "no-store" });

export function DashboardOnboardingHeader({ customerId, siteId, handoffPath }) {
  const { hasPermission } = useAuth();
  const canManageSites = hasPermission("sites.manage");
  const [resolved, setResolved] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dashboardHeading = useRef(null);
  const voluntaryEntry = useRef(null);
  const focusAfterDismissal = useRef(false);
  const pair = customerId && siteId ? onboardingPath(customerId, siteId) : null;
  const scope = JSON.stringify([pair, handoffPath, canManageSites]);
  const { entry, recovery } = resolved?.scope === scope ? resolved : {};

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    setError("");
    // Use one status response per Site for both ordinary entry and recovery.
    const statuses = new Map();
    function read(path) {
      if (!path) return null;
      if (!statuses.has(path)) statuses.set(path, request(path, { signal }).catch(() => null));
      return statuses.get(path);
    }
    async function load() {
      const [status, handoffStatus] = await Promise.all([read(pair), read(handoffPath)]);
      if (signal.aborted) return;
      const kind = dashboardOnboardingEntry(status);
      const handoffKind = dashboardOnboardingEntry(handoffStatus);
      const recovery = handoffStatus?.can_manage && handoffStatus.progress
        && ["continue", "completed"].includes(handoffKind)
        ? { href: handoffPath, customer: handoffStatus.customer, site: handoffStatus.site } : null;
      if (kind !== "voluntary") {
        setResolved({ scope, recovery, entry: { kind, href: pair, status } });
        return;
      }
      const options = canManageSites ? await request("/onboarding/contexts", { signal }).catch(() => null) : null;
      if (signal.aborted) return;
      if (!Array.isArray(options?.sites) || !Array.isArray(options.customers)) {
        setResolved({ scope, recovery, entry: null });
        return;
      }
      const resumable = options.sites.filter(({ status }) => canContinueSetup(status));
      if (resumable.length === 1) {
        const site = resumable[0];
        const href = onboardingPath(site.customer_id, site.id);
        if (href !== recovery?.href) {
          const shared = await read(href);
          if (signal.aborted) return;
          if (dashboardOnboardingEntry(shared) === "continue") {
            setResolved({ scope, recovery, entry: { kind: "continue", href, status: shared, otherSite: true } });
            return;
          }
        }
      }
      const entry = status?.status === "not_started" && status.can_manage && !status.invitation?.dismissed
        ? { kind: "start", href: pair, status }
        : options.customers.length || options.can_add_customer ? { kind: "voluntary" } : null;
      setResolved({ scope, recovery, entry });
    }
    load();
    return () => controller.abort();
  }, [canManageSites, pair, handoffPath, scope]);

  useEffect(() => {
    if (!focusAfterDismissal.current) return;
    focusAfterDismissal.current = false;
    (voluntaryEntry.current ?? dashboardHeading.current)?.focus();
  }, [entry]);

  async function dismiss() {
    setBusy(true);
    setError("");
    try {
      await request(`${pair}/invitation/dismiss`, { method: "POST" });
      focusAfterDismissal.current = true;
      setResolved(old => old?.scope === scope ? {
        ...old, entry: entry.status.can_manage || canManageSites ? { kind: "voluntary" } : null,
      } : old);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  }

  const completed = entry?.kind === "completed" && entry.status.can_manage;
  const showRecovery = recovery && !(completed && recovery.href === entry.href);
  return <>
    <PageHeader title="Dashboard" headingRef={dashboardHeading} description="Your environment, built from recorded knowledge."
      actions={completed
        ? <Button href={entry.href}><NavigationIcon name="compass" />Guided setup</Button> : undefined} />
    {showRecovery && <SetupRecovery recovery={recovery} otherSite={recovery.href !== pair} />}
    {(!showRecovery || entry?.href !== recovery.href) &&
      <OnboardingEntry entry={entry} pair={pair} error={error} busy={busy} dismiss={dismiss} voluntaryEntry={voluntaryEntry} />}
  </>;
}

function SetupRecovery({ recovery, otherSite }) {
  const { customer, site, href } = recovery;
  return <p className="status-banner" role="status">
    {otherSite && <>{customer.name} / {site.name}{" "}</>}
    <Button href={href} variant="quiet">Open guided setup</Button>
  </p>;
}

function OnboardingEntry({ entry, pair, error, busy, dismiss, voluntaryEntry }) {
  if (!entry || entry.kind === "completed") return null;
  if (entry.kind === "voluntary") return <section className={styles.dashboardEntry} aria-label="Guided setup">
    <Button href={entry.href ?? "/onboarding"} ref={voluntaryEntry} variant="quiet">Guided setup</Button>
  </section>;
  if (entry.kind === "continue") {
    const { progress, site } = entry.status;
    const profile = PROFILES[progress?.environment_profile ?? progress?.draft_profile];
    const index = STAGES.findIndex(([key]) => key === progress?.current_stage);
    return <Surface className={styles.invitation} role="region" aria-label="Guided setup">
      <div>
        <h2>{profile ? `Continue your ${profile} setup` : "Continue your guided setup"}</h2>
        {index >= 0 && <p>Step {index + 1} of {STAGES.length} · {STAGES[index][1]}</p>}
        {entry.otherSite && <p>{site.name}</p>}
      </div>
      <div className={styles.actions}>
        <Button href={entry.href} variant="primary">Resume</Button>
        <Button href="/onboarding" variant="quiet">Guided setup</Button>
      </div>
    </Surface>;
  }
  if (entry.kind === "start") return <section className={styles.dashboardEntry} aria-label="Guided setup">
    <Button href={entry.href}>Start guided setup</Button>
    <Button href="/onboarding" variant="quiet">Guided setup</Button>
  </section>;

  return <Surface className={`${styles.invitation} ${styles.welcome}`} role="region" aria-label="Optional guided setup">
    <div className={styles.welcomeIntro}>
      <span className={styles.welcomeIcon}><NavigationIcon name="compass" /></span>
      <div>
        <h2>Welcome to Atlas Impact</h2>
        <p>{entry.status.can_manage
          ? "Guided setup helps you record your environment, add integrations and link Services to the Assets that support them. Save your progress and return whenever you’re ready."
          : "A Site manager can run guided setup for this Site."}</p>
      </div>
    </div>
    <div className={styles.actions}>
      {entry.status.can_manage && <Button href={pair} variant="primary">Start guided setup</Button>}
      <Button loading={busy} onClick={dismiss}>{entry.status.can_manage ? "Set up manually" : "Dismiss invitation"}</Button>
    </div>
    {error && <p className={`error-banner ${styles.welcomeError}`} role="alert">{error}</p>}
  </Surface>;
}
