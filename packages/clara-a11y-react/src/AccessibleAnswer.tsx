import type { CSSProperties } from "react";
import { toDocument, type ControllerState, type DocumentOptions } from "@clara-a11y/core";

export interface AccessibleAnswerLabels {
  toolbarLabel?: string;
  stopUpdating?: string;
  resumeUpdating?: string;
  readAsDocument?: string;
  streamView?: string;
  pausedStatus?: string;
  doneStatus?: string;
}

export interface AccessibleAnswerProps {
  state: ControllerState;
  onToggleFreeze?: () => void;
  onToggleDocumentView?: () => void;
  lang?: string;
  documentOptions?: DocumentOptions;
  labels?: AccessibleAnswerLabels;
  className?: string;
  style?: CSSProperties;
}

const DEFAULT_LABELS: Required<AccessibleAnswerLabels> = {
  toolbarLabel: "Answer reading controls",
  stopUpdating: "Stop updating",
  resumeUpdating: "Resume updating",
  readAsDocument: "Read as document",
  streamView: "Stream view",
  pausedStatus: "Screen updates paused; answer continues in background.",
  doneStatus: "Answer complete.",
};

/**
 * Accessible renderer for a streamed or finished AI response.
 *
 * Keeps text static while frozen, never puts a live region on the article
 * itself (only a single polite status line for control/completion feedback),
 * and lets the reader switch to a navigable Document View without changing words.
 */
export function AccessibleAnswer({
  state,
  onToggleFreeze,
  onToggleDocumentView,
  lang,
  documentOptions,
  labels,
  className,
  style,
}: AccessibleAnswerProps) {
  const L = { ...DEFAULT_LABELS, ...labels };
  const isDoc = state.mode === "document";
  const docHtml = isDoc
    ? (state.document?.html ??
      toDocument(state.done ? state.fullText : state.committedText, documentOptions).html)
    : null;

  const statusText = state.done
    ? L.doneStatus
    : state.frozen
      ? `${L.pausedStatus}${state.pendingChars > 0 ? ` (+${state.pendingChars})` : ""}`
      : "";

  return (
    <section className={className ? `clara-answer ${className}` : "clara-answer"} style={style} lang={lang}>
      <div
        role="toolbar"
        aria-label={L.toolbarLabel}
        className="clara-answer-toolbar"
        style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginBottom: "10px" }}
      >
        {!state.done && onToggleFreeze && (
          <button type="button" aria-pressed={state.frozen} onClick={onToggleFreeze}>
            {state.frozen ? L.resumeUpdating : L.stopUpdating}
          </button>
        )}
        {onToggleDocumentView && (
          <button type="button" aria-pressed={isDoc} onClick={onToggleDocumentView}>
            {isDoc ? L.streamView : L.readAsDocument}
          </button>
        )}
      </div>

      {statusText && (
        <p role="status" aria-live="polite" className="clara-answer-status" style={{ fontSize: "0.9em", margin: "0 0 8px" }}>
          {statusText}
        </p>
      )}

      {isDoc && docHtml !== null ? (
        <div dangerouslySetInnerHTML={{ __html: docHtml }} />
      ) : (
        <div className="clara-stream-body" style={{ whiteSpace: "pre-wrap" }}>
          {state.committedText}
        </div>
      )}
    </section>
  );
}
