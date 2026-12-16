import { Link } from "react-router-dom";
import { StatusPill } from "../components/ui/primitives";

interface PlaceholderWorkspaceProps {
  title: string;
  subtitle: string;
  stageLabel: string;
  description: string;
  relatedLinks: ReadonlyArray<{ to: string; label: string }>;
}

/** Honest Stage-1 boundary placeholder for new v3.3.8 routes awaiting backend read models in Stage 3-4. */
export function PlaceholderWorkspacePage({
  title,
  subtitle,
  stageLabel,
  description,
  relatedLinks,
}: PlaceholderWorkspaceProps) {
  return (
    <section className="v338-placeholder">
      <div className="v338-placeholder-head">
        <div>
          <span className="v338-eyebrow">{stageLabel}</span>
          <h1>{title}</h1>
          <p className="v338-placeholder-sub">{subtitle}</p>
        </div>
        <StatusPill tone="warn">后端 Read Model 待接入 · 无交易许可</StatusPill>
      </div>

      <p className="v338-placeholder-desc">{description}</p>

      <div className="v338-placeholder-actions">
        {relatedLinks.map((item) => (
          <Link key={item.to} to={item.to} className="v338-btn">
            {item.label} →
          </Link>
        ))}
      </div>
    </section>
  );
}
