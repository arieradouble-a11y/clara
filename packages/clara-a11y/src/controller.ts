/**
 * Framework-agnostic state controller combining safe streaming `Delivery`
 * (with "Stop updating" freeze/thaw) and static `DocumentView`.
 *
 * Works in React, Vue, Svelte, Web Components, or plain JS with zero deps.
 */
import { DEFAULT_POLICY, Delivery, type DeliveryPolicy } from "./delivery.js";
import { toDocument, type DocumentOptions, type DocumentViewResult } from "./docview.js";

export type ViewMode = "stream" | "document";

export interface ControllerState {
  policy: DeliveryPolicy;
  mode: ViewMode;
  frozen: boolean;
  done: boolean;
  commits: number;
  committedText: string;
  pendingChars: number;
  fullText: string;
  document: DocumentViewResult | null;
}

export interface ControllerOptions {
  policy?: DeliveryPolicy;
  initialMode?: ViewMode;
  documentOptions?: DocumentOptions;
  onCommit?: (chunk: string, state: ControllerState) => void;
  onStateChange?: (state: ControllerState) => void;
}

export class LiveDeliveryController {
  private delivery: Delivery;
  private mode: ViewMode;
  private done = false;
  private committedText = "";
  private fullText = "";
  private doc: DocumentViewResult | null = null;
  private readonly docOptions: DocumentOptions;
  private readonly onCommit?: (chunk: string, state: ControllerState) => void;
  private readonly onStateChange?: (state: ControllerState) => void;

  constructor(options: ControllerOptions = {}) {
    this.delivery = new Delivery(options.policy ?? DEFAULT_POLICY);
    this.mode = options.initialMode ?? "stream";
    this.docOptions = options.documentOptions ?? {};
    this.onCommit = options.onCommit;
    this.onStateChange = options.onStateChange;
  }

  get state(): ControllerState {
    return {
      policy: this.delivery.policy,
      mode: this.mode,
      frozen: this.delivery.frozen,
      done: this.done,
      commits: this.delivery.commits,
      committedText: this.committedText,
      pendingChars: this.delivery.pending.length,
      fullText: this.fullText,
      document: this.doc,
    };
  }

  feed(delta: string): string[] {
    if (!delta) return [];
    this.fullText += delta;
    const chunks = this.delivery.feed(delta);
    this.applyChunks(chunks);
    if (this.mode === "document" && chunks.length > 0) {
      this.doc = toDocument(this.committedText, this.docOptions);
    }
    this.emitState();
    return chunks;
  }

  /** "Stop updating": pauses screen mutations without stopping upstream tokens. */
  freeze(): void {
    this.delivery.freeze();
    this.emitState();
  }

  /** Resume updating and commit any safe boundaries that arrived while frozen. */
  thaw(): string[] {
    const chunks = this.delivery.thaw();
    this.applyChunks(chunks);
    if (this.mode === "document" && chunks.length > 0) {
      this.doc = toDocument(this.committedText, this.docOptions);
    }
    this.emitState();
    return chunks;
  }

  /** Switch between append-only stream view and static navigable document view. */
  setMode(mode: ViewMode): DocumentViewResult | null {
    this.mode = mode;
    if (mode === "document") {
      const source = this.done ? this.fullText : this.committedText;
      this.doc = toDocument(source, this.docOptions);
    }
    this.emitState();
    return this.doc;
  }

  /** End of upstream stream: releases freeze, commits tail, builds final document. */
  finish(): string {
    const tail = this.delivery.close();
    this.done = true;
    if (tail) {
      this.applyChunks([tail]);
    }
    this.doc = toDocument(this.fullText, this.docOptions);
    this.emitState();
    return tail;
  }

  reset(policy?: DeliveryPolicy): void {
    this.delivery = new Delivery(policy ?? this.delivery.policy);
    this.done = false;
    this.committedText = "";
    this.fullText = "";
    this.doc = null;
    this.emitState();
  }

  private applyChunks(chunks: string[]): void {
    for (const chunk of chunks) {
      this.committedText += chunk;
      this.onCommit?.(chunk, this.state);
    }
  }

  private emitState(): void {
    this.onStateChange?.(this.state);
  }
}
