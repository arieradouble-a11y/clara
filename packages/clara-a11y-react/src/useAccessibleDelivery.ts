import { useCallback, useRef, useState } from "react";
import {
  DEFAULT_POLICY,
  LiveDeliveryController,
  type ControllerState,
  type DeliveryPolicy,
  type DocumentOptions,
  type ViewMode,
} from "@clara-a11y/core";

export interface UseAccessibleDeliveryOptions {
  policy?: DeliveryPolicy;
  initialMode?: ViewMode;
  documentOptions?: DocumentOptions;
}

export interface AccessibleDeliveryHandle {
  state: ControllerState;
  feed: (delta: string) => string[];
  freeze: () => void;
  thaw: () => string[];
  toggleFreeze: () => void;
  setMode: (mode: ViewMode) => void;
  toggleDocumentView: () => void;
  finish: () => string;
  reset: (policy?: DeliveryPolicy) => void;
}

/**
 * React hook wrapping `@clara-a11y/core`'s `LiveDeliveryController`.
 *
 * Gives any streaming AI chat UI safe update boundaries (`block`/`sentence`/
 * `complete`), a "Stop updating" (`freeze`/`thaw`) control that never cancels
 * generation, and an instant zero-rewrite "Read as document" toggle.
 */
export function useAccessibleDelivery(
  options: UseAccessibleDeliveryOptions = {},
): AccessibleDeliveryHandle {
  const ctrlRef = useRef<LiveDeliveryController | null>(null);
  if (ctrlRef.current === null) {
    ctrlRef.current = new LiveDeliveryController({
      policy: options.policy ?? DEFAULT_POLICY,
      initialMode: options.initialMode ?? "stream",
      documentOptions: options.documentOptions,
    });
  }

  const [state, setState] = useState<ControllerState>(() => ctrlRef.current!.state);

  const sync = useCallback(() => {
    setState(ctrlRef.current!.state);
  }, []);

  const feed = useCallback(
    (delta: string) => {
      const out = ctrlRef.current!.feed(delta);
      sync();
      return out;
    },
    [sync],
  );

  const freeze = useCallback(() => {
    ctrlRef.current!.freeze();
    sync();
  }, [sync]);

  const thaw = useCallback(() => {
    const out = ctrlRef.current!.thaw();
    sync();
    return out;
  }, [sync]);

  const toggleFreeze = useCallback(() => {
    if (ctrlRef.current!.state.frozen) {
      ctrlRef.current!.thaw();
    } else {
      ctrlRef.current!.freeze();
    }
    sync();
  }, [sync]);

  const setMode = useCallback(
    (mode: ViewMode) => {
      ctrlRef.current!.setMode(mode);
      sync();
    },
    [sync],
  );

  const toggleDocumentView = useCallback(() => {
    const next: ViewMode = ctrlRef.current!.state.mode === "document" ? "stream" : "document";
    ctrlRef.current!.setMode(next);
    sync();
  }, [sync]);

  const finish = useCallback(() => {
    const tail = ctrlRef.current!.finish();
    sync();
    return tail;
  }, [sync]);

  const reset = useCallback(
    (policy?: DeliveryPolicy) => {
      ctrlRef.current!.reset(policy);
      sync();
    },
    [sync],
  );

  return {
    state,
    feed,
    freeze,
    thaw,
    toggleFreeze,
    setMode,
    toggleDocumentView,
    finish,
    reset,
  };
}
