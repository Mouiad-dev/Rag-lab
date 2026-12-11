// Shared classes for native form controls so pages match the shadcn look without extra wrappers.
const base =
  "w-full min-w-0 rounded-lg border border-field-border bg-transparent px-2.5 text-sm outline-none transition-colors focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20";

export const selectClass = `${base} h-8`;
export const inputClass = `${base} h-8`;
export const textareaClass = `${base} min-h-20 py-1.5`;
export const labelClass = "flex min-w-0 flex-col gap-1 text-sm font-medium";
