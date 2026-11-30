"use client";

import { Button } from "./button";

import { useEffect, useMemo, useRef, useState } from "react";
import { NavigationIcon } from "./navigation-icon.mjs";
import { presentationAttributes, presentationIcon } from "../lib/presentation.mjs";
import { showcaseLayout, showcaseModel } from "../lib/showcase.mjs";
import { showcaseResources, exportShowcasePng } from "../lib/showcase-export.mjs";
import { assertShowcaseRouteEndpoints } from "../lib/showcase-routes.mjs";
import { SHOWCASE_FONT_FAMILY, SHOWCASE_FONT_WEIGHT, SHOWCASE_TEXT_RENDERING, SHOWCASE_NAME_FONT_SIZE,
  SHOWCASE_NAME_LINE_HEIGHT, SHOWCASE_TITLE_FONT_SIZE, SHOWCASE_CATEGORY_FONT_SIZE } from "../lib/showcase-text.mjs";

// Header/category budgets are independent of browser width. Asset name lines
// are measured with their local rectangles before shared placement and routing.
let textMeasure;
function fitted(value, width, size, weight = 400, keepSuffix = false) {
  const letters = Array.from(value || "");
  if (typeof document === "undefined") return value;
  textMeasure ||= document.createElement("canvas").getContext("2d");
  if (!textMeasure) return value;
  textMeasure.font = `${weight} ${size}px ${SHOWCASE_FONT_FAMILY}`;
  if (textMeasure.measureText(value || "").width <= width) return value;
  // Compact Assets must remain distinguishable in the exported image, including
  // numbered host/workload peers. Preserve both ends when the name is too long.
  if (keepSuffix) {
    let count = letters.length;
    while (count > 1) {
      const tail = Math.max(1, Math.floor(count / 3)), head = count - tail;
      const label = `${letters.slice(0, head).join("")}…${letters.slice(-tail).join("")}`;
      if (textMeasure.measureText(label).width <= width) return label;
      count--;
    }
    return "…";
  }
  while (letters.length && textMeasure.measureText(`${letters.join("")}…`).width > width) letters.pop();
  return `${letters.join("")}…`;
}
function Icon({ node, resources, x, y, size = 22 }) {
  const record = node.category || node.network;
  const source = resources?.icons[node.key];
  const inset = size <= 24 ? 1 : 4;
  return <g transform={`translate(${x} ${y})`} {...presentationAttributes(record)}>
    <rect width={size} height={size} rx="9" style={{ fill: "var(--identity-tile)" }} />
    {source ? <image href={source} x={inset} y={inset} width={size - inset * 2} height={size - inset * 2} /> :
      <svg x={inset} y={inset} width={size - inset * 2} height={size - inset * 2} viewBox="0 0 24 24" style={{ color: "var(--identity-foreground)" }}><NavigationIcon name={presentationIcon(record?.icon_key, node.network ? "network" : "infrastructure").navigation} /></svg>}
  </g>;
}
function Tile({ node, resources, x = 0, y = 0, compact = false, width = 184, height = 22 }) {
  const iconSize = 22, textX = iconSize + 6, fontSize = SHOWCASE_NAME_FONT_SIZE;
  const textWidth = width - textX;
  return <g transform={`translate(${x} ${y})`} data-showcase-asset={node.asset?.id} data-text-width={textWidth}>
    <title>{node.name}</title>
    {compact && <rect width={width} height={height} rx="4" fill="#ffffff" fillOpacity=".65" stroke="none" />}
    <Icon node={node} resources={resources} x={0} y={(height - iconSize) / 2} size={iconSize} />
    <text x={textX} y={node.nameLayout.lines.length > 1 ? 16 : compact ? 16 + (height - 22) / 2 : 20} fontSize={fontSize} fontWeight={SHOWCASE_FONT_WEIGHT}>
      {node.nameLayout.lines.map((line, index) => <tspan key={index} x={textX} dy={index ? SHOWCASE_NAME_LINE_HEIGHT : 0}>{line}</tspan>)}
    </text>
  </g>;
}

function Scene({ layout, site, resources, svgRef }) {
  assertShowcaseRouteEndpoints(layout);
  const headerRight = layout.sceneWidth - 32;
  const titleX = 248;
  const brandingSpace = 192;
  return <svg ref={svgRef} xmlns="http://www.w3.org/2000/svg" viewBox={`0 0 ${layout.sceneWidth} ${layout.sceneHeight}`} width={layout.sceneWidth} height={layout.sceneHeight} role="img" aria-label={`${site.name} — Atlas Showcase`} className="showcase-scene" style={{ display: "block", width: "100%", height: "auto", colorScheme: "light", background: "#ffffff", fontFamily: SHOWCASE_FONT_FAMILY, textRendering: SHOWCASE_TEXT_RENDERING, color: "#17283e", fill: "#17283e" }} data-stage={layout.stage}>
    <title>{site.name} — Atlas Showcase</title>
    <desc>Whole-site infrastructure. Asset relationships determine branches. Category groups stay with their hosts. Logical Networks and interface memberships are excluded.</desc>
    <rect width={layout.sceneWidth} height={layout.sceneHeight} fill="#ffffff" />
    {resources?.logo ? <image href={resources.logo} x="26" y="10" width="164" height="62" /> : <text x="32" y="52" fontSize="26" fontWeight="700">Atlas Impact</text>}
    <path d="M222 23V63" stroke="#cbd5e1" strokeWidth="1.5" />
    <text x={titleX} y="55" fontSize={SHOWCASE_TITLE_FONT_SIZE} fontWeight={SHOWCASE_FONT_WEIGHT}><title>{site.name}</title>{fitted(site.name, headerRight - brandingSpace - titleX, SHOWCASE_TITLE_FONT_SIZE, SHOWCASE_FONT_WEIGHT)}</text>
    <text x={headerRight} y="55" textAnchor="end" fontSize="18" fill="#526477">www.ourplace.team</text>
    <path d={`M32 84H${headerRight}`} stroke="#e4eaf0" />
    <g transform={`translate(${layout.x} ${layout.y}) scale(${layout.scale})`}>
      {layout.footer && <g><rect {...layout.footer} rx="10" fill="#fafbfc" stroke="#e1e7ee" strokeDasharray="4 4" /><text x={layout.footer.x + 12} y={layout.footer.y + 20} fontSize="14" fontWeight="600">Unconnected / Other</text></g>}
      <g fill="none" stroke="#64788f" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round">
        {layout.routes.map(route => <path key={route.key} d={route.path} data-showcase-connector={route.key}
          data-showcase-source={route.sourceEndpoint.key} data-showcase-target={route.targetEndpoint.key} />)}
      </g>
      {layout.positionLabels.map(label => <text key={label.key} x={label.x + 4} y={label.y + 12} fontSize="14" fill="#617185" data-showcase-position={label.positionId}><title>{label.name}</title>{fitted(label.name, label.width - 8, 14)}</text>)}
      {layout.items.map(item => <g key={item.key} transform={`translate(${item.x} ${item.y})`} data-showcase-item={item.key} data-showcase-kind={item.kind} {...presentationAttributes(item.category || item.network)}>
        {item.kind === "asset" ? <>
          <rect width={item.cardWidth} height={item.cardHeight} rx="8" fill="#ffffff" stroke="#d8e2ee" />
          <Tile node={item} resources={resources} x={8} y={5} width={item.cardWidth - 16} height={item.cardHeight - 10} />
        </> : <>
          <rect width={item.cardWidth} height={item.cardHeight} rx="10" style={{ fill: "var(--identity-tint)", stroke: "var(--identity-border)" }} />
          <text x="12" y="21" fontSize={SHOWCASE_CATEGORY_FONT_SIZE} fontWeight={SHOWCASE_FONT_WEIGHT} style={{ fill: "var(--identity-foreground)" }}><title>{item.name}</title>{fitted(item.name, item.cardWidth - 24, SHOWCASE_CATEGORY_FONT_SIZE, SHOWCASE_FONT_WEIGHT)}</text>
          {item.kind === "type" && <text x="12" y={item.cardHeight - 10} fontSize="14" fill="#526477">{item.members.length} devices</text>}
          {item.preview.map((node, index) => <Tile key={node.key} node={node} resources={resources} compact width={item.memberWidth} height={item.memberHeight} x={12 + (index % item.memberColumns) * (item.memberWidth + item.memberGap)} y={item.memberTop + Math.floor(index / item.memberColumns) * item.memberRow} />)}
          {item.hiddenCount > 0 && <g><rect x={item.cardWidth - 65} y={item.cardHeight - 25} width="51" height="20" rx="10" style={{ fill: "var(--identity-tile)" }} /><text x={item.cardWidth - 39} y={item.cardHeight - 10} textAnchor="middle" fontSize="14" fontWeight="600" style={{ fill: "var(--identity-foreground)" }}>+{item.hiddenCount}</text></g>}
        </>}
      </g>)}
    </g>
  </svg>;
}

export function Showcase({ data, site }) {
  const layout = useMemo(() => showcaseLayout(showcaseModel(data, site?.id)), [data, site?.id]);
  const [loaded, setLoaded] = useState(null), [exporting, setExporting] = useState(false), [error, setError] = useState("");
  const svg = useRef(null);
  const resources = loaded?.layout === layout ? loaded.resources : null;
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" && layout.diagnostics) console.debug("Showcase layout diagnostics", layout.diagnostics);
    if (!layout.complete) return;
    const controller = new AbortController();
    setError("");
    showcaseResources(layout, process.env.NEXT_PUBLIC_API_URL, controller.signal).then(resources => {
      if (!controller.signal.aborted) setLoaded({ layout, resources });
    }).catch(() => { if (!controller.signal.aborted) setError("Unable to prepare the Showcase images. Reload the page to try again."); });
    return () => controller.abort();
  }, [layout]);
  if (!site) return <p className="empty-state" role="status">Select a current site to create its Showcase.</p>;
  if (!layout.complete) return <>
    <p className="empty-state" role="status">{layout.reason}</p>
    {/* Temporary test-environment diagnostics. Remove this block after investigation. */}
    {process.env.NODE_ENV !== "production" && layout.reason.startsWith("Showcase incomplete") && layout.diagnostics &&
      <pre aria-label="Showcase diagnostics" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
        {[
          ["Authorised Asset count", layout.diagnostics.assetCount],
          ["Visible Asset tile count", layout.diagnostics.visibleAssetTileCount],
          ["Root count", layout.diagnostics.rootCount],
          ["Component count", layout.diagnostics.componentCount],
          ["Natural topologyBounds width", layout.diagnostics.naturalContentWidth],
          ["Natural topologyBounds height", layout.diagnostics.naturalContentHeight],
          ["Required logical poster width", layout.diagnostics.requiredPosterWidth],
          ["Required logical poster height", layout.diagnostics.requiredPosterHeight],
          ["Maximum supported width", layout.diagnostics.maximumSupportedWidth],
          ["Maximum supported height", layout.diagnostics.maximumSupportedHeight],
          ["Scale at maximum supported dimensions", layout.diagnostics.scaleAtMaximumDimensions],
          ["Required/final scale", layout.diagnostics.finalScale],
          ["Readability floor", layout.diagnostics.readabilityFloor],
          ["routeTopologyEdges succeeded", layout.diagnostics.boundsIncludeRoutes],
          ["Incomplete/failure reason", layout.diagnostics.failureReason || layout.reason],
          ...(layout.diagnostics.routingError ? [["Routing error", layout.diagnostics.routingError]] : []),
          ["Any collapse attempted", layout.diagnostics.workloadCollapseAttempted],
          ...(layout.diagnostics.routingFailure ? [["Routing failure detail", JSON.stringify(layout.diagnostics.routingFailure)]] : []),
          ...(layout.diagnostics.presentationFailure ? [["Presentation endpoint failure", JSON.stringify(layout.diagnostics.presentationFailure)]] : []),
        ].map(([label, value]) => `${label}: ${value ?? "Unavailable"}`).join("\n")}
      </pre>}
  </>;
  async function download() {
    setExporting(true); setError("");
    try { await exportShowcasePng(svg.current, site.name); }
    catch (e) { setError(e.message || "Unable to export the PNG. Please try again."); }
    finally { setExporting(false); }
  }
  return <section aria-label="Showcase" className="showcase">
    <div className="showcase-actions"><p>A shareable view of {site.name}.</p><Button type="button" variant="primary" disabled={!resources || exporting} onClick={download}>{exporting ? "Exporting…" : "Export PNG"}</Button></div>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {!resources && <p role="status">Preparing Showcase images…</p>}
    <div className="showcase-frame" style={{ aspectRatio: `${layout.sceneWidth} / ${layout.sceneHeight}` }}><Scene layout={layout} site={site} resources={resources} svgRef={svg} /></div>
  </section>;
}
