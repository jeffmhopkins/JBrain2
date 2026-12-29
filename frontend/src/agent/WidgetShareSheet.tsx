// A library widget's share sheet: mint a revocable, no-login link to one widget's picture, copy
// or send it (shown once; only its hash is stored), see how often it was opened, and revoke it.
// The chat share sheet's layout and rows (`cshare`). Anyone with the link sees the title, the
// description and the picture, redrawn when they open it (at most every two minutes) from the
// sources and files the widget already has, with its inputs at their defaults. A widget saved
// from a health, finance or location chat can't be shared: the server refuses it, and the page
// says so before the sheet opens.

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, type MintedWidgetShare, type WidgetShareLink, api } from "../api/client";
import { Sheet } from "../components/Sheet";
import { CopyIcon, EyeIcon, LinkIcon } from "../components/icons";
import { widgetShareUrl } from "./widgetShare";

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function usage(link: WidgetShareLink): string {
  const opened =
    link.view_count === 0
      ? "Not opened yet"
      : `Opened ${link.view_count} time${link.view_count === 1 ? "" : "s"}`;
  return link.last_viewed_at ? `${opened} · last ${when(link.last_viewed_at)}` : opened;
}

async function copyText(value: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}

export function WidgetShareSheet({
  item,
  onClose,
}: {
  item: { id: string; title: string; hosts: string[]; files: unknown[] };
  onClose: () => void;
}): ReactNode {
  const [links, setLinks] = useState<WidgetShareLink[] | null>(null);
  const [minted, setMinted] = useState<MintedWidgetShare | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  const reload = useCallback(async () => {
    try {
      setLinks(await api.widgetShares(item.id));
    } catch {
      setStatus("Couldn’t load this widget’s links.");
    }
  }, [item.id]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function mint(): Promise<void> {
    setBusy(true);
    try {
      const m = await api.mintWidgetShare(item.id);
      setMinted(m);
      setStatus(
        (await copyText(widgetShareUrl(m.token)))
          ? "Link created and copied"
          : "Link created. Copy it below.",
      );
      void reload();
    } catch (err) {
      const said = err instanceof ApiError && err.status === 422 ? err.message : "";
      setStatus(
        said && !said.startsWith("Request failed") ? said : "Couldn’t create the link. Try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function send(url: string): Promise<void> {
    if (typeof navigator.share === "function") {
      try {
        await navigator.share({ title: item.title, url });
        return;
      } catch {
        // A canceled share sheet is not an error; fall back to the clipboard.
      }
    }
    setStatus((await copyText(url)) ? "Link copied" : "Couldn’t copy. Select the link instead.");
  }

  async function revoke(id: string): Promise<void> {
    try {
      await api.revokeWidgetShare(id);
      setLinks((xs) => xs?.filter((x) => x.id !== id) ?? xs);
      if (minted?.id === id) setMinted(null);
      setStatus("Link revoked");
    } catch {
      setStatus("Couldn’t revoke the link. Try again.");
    }
  }

  const others = (links ?? []).filter((l) => l.id !== minted?.id);
  const url = minted ? widgetShareUrl(minted.token) : null;
  const reads = [
    item.hosts.length ? `the sites it fetches (${item.hosts.join(", ")})` : "",
    item.files.length ? "its files" : "",
  ].filter(Boolean);

  return (
    <Sheet title="Share widget" onClose={onClose}>
      <div className="cshare">
        <p className="cshare-chat">{item.title}</p>
        <p className="cshare-sub">
          Anyone with the link sees its picture, title and description, without signing in. Opening
          the link redraws the picture (at most every two minutes)
          {reads.length ? ` from ${reads.join(" and ")}` : ""}, with its inputs at their defaults.
          They can’t change it or see its code, sources or files.
        </p>

        {minted && url && (
          <>
            <div className="cshare-link">
              <span className="cshare-url">{url}</span>
              <button
                type="button"
                className="cshare-copy"
                onClick={async () =>
                  setStatus(
                    (await copyText(url))
                      ? "Link copied"
                      : "Couldn’t copy. Select the link instead.",
                  )
                }
              >
                <CopyIcon size={14} /> Copy
              </button>
            </div>
            <button type="button" className="cshare-send" onClick={() => void send(url)}>
              Send with…
            </button>
            <p className="cshare-once">Copy it now. The link isn’t shown again.</p>
            <div className="cshare-row">
              <EyeIcon size={14} />
              <span className="cshare-usage">{usage(minted)}</span>
              <button
                type="button"
                className="cshare-revoke"
                onClick={() => void revoke(minted.id)}
              >
                Revoke
              </button>
            </div>
          </>
        )}

        {!minted && (
          <button type="button" className="cshare-mint" disabled={busy} onClick={() => void mint()}>
            <LinkIcon size={17} />
            {busy ? "Creating…" : "Create share link"}
          </button>
        )}

        {others.length > 0 && (
          <div className="cshare-list">
            <div className="cshare-list-h">Active links</div>
            {others.map((l) => (
              <div key={l.id} className="cshare-row">
                <LinkIcon size={14} />
                <span className="cshare-usage">
                  Created {when(l.created_at)} · {usage(l)}
                </span>
                <button type="button" className="cshare-revoke" onClick={() => void revoke(l.id)}>
                  Revoke
                </button>
              </div>
            ))}
          </div>
        )}

        <p className="cshare-status" aria-live="polite">
          {status}
        </p>
      </div>
    </Sheet>
  );
}
