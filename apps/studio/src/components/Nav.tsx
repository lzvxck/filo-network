"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import ThemeToggle from "./ThemeToggle";

const links = [
  { href: "/chat", label: "Chat" },
  { href: "/workspaces", label: "Workspaces" },
  { href: "/", label: "Trajectories" },
  { href: "/agents", label: "Agents" },
  { href: "/dispatch", label: "Dispatch" },
  { href: "/export", label: "Export" },
  { href: "/marketplace", label: "Marketplace" },
  { href: "/memory", label: "Memory" },
  { href: "/settings", label: "Settings" },
];

export default function Nav() {
  const path = usePathname();

  return (
    <nav
      style={{
        position: "sticky",
        top: 0,
        zIndex: 50,
        background: "var(--nav-bg)",
        backdropFilter: "blur(12px)",
        borderBottom: "1px solid var(--border)",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        padding: "0 32px",
        height: 52,
      }}
    >
      <Link
        href="/"
        style={{
          fontWeight: 700,
          fontSize: 13,
          letterSpacing: "1.17px",
          textTransform: "uppercase",
          color: "var(--spectral)",
        }}
      >
        Filo Studio
      </Link>

      <div style={{ display: "flex", alignItems: "center", gap: 32 }}>
        {links.map(({ href, label }) => {
          const active = path === href || (href !== "/" && path.startsWith(href));
          return (
            <Link
              key={href}
              href={href}
              style={{
                fontSize: 13,
                fontWeight: 700,
                letterSpacing: "1.17px",
                textTransform: "uppercase",
                color: active ? "var(--spectral)" : "var(--dim)",
                transition: "color 0.15s",
              }}
            >
              {label}
            </Link>
          );
        })}
        <ThemeToggle />
      </div>
    </nav>
  );
}
