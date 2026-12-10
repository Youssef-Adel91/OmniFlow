import { create } from "zustand";

/** Off-canvas dashboard menu (below the `lg` breakpoint). Not persisted: it always starts closed. */
export const useMobileNav = create<{ open: boolean; setOpen: (v: boolean) => void }>((set) => ({
  open: false,
  setOpen: (open) => set({ open }),
}));
