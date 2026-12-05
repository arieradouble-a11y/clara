# `@clara-a11y/react`

React hook and accessible answer component built on [`@clara-a11y/core`](../clara-a11y).

## Usage

```tsx
import { AccessibleAnswer, useAccessibleDelivery, BLOCK } from "@clara-a11y/react";

export function ChatReply() {
  const delivery = useAccessibleDelivery({
    policy: BLOCK,
    documentOptions: { tocLabel: "Contents", codeLabel: "Code" },
  });

  // Feed tokens from any SSE/WebSocket LLM stream:
  // delivery.feed(chunk);
  // delivery.finish();

  return (
    <AccessibleAnswer
      state={delivery.state}
      onToggleFreeze={delivery.toggleFreeze}
      onToggleDocumentView={delivery.toggleDocumentView}
      lang="en"
    />
  );
}
```
