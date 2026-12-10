/** Swift Home look for Clerk's <SignIn/> and <SignUp/>: the shell renders its own title, so Clerk's header is hidden. Behaviour is untouched. */
export const clerkAppearance = {
  variables: {
    colorPrimary: "#C9A961",
    colorText: "#0B1220",
    colorTextSecondary: "#475569",
    colorTextOnPrimaryBackground: "#0B1220",
    colorBackground: "#FFFFFF",
    colorInputBackground: "#FFFFFF",
    colorInputText: "#0B1220",
    borderRadius: "0.75rem",
    fontFamily: "var(--font-cairo), var(--font-inter), system-ui, sans-serif",
    fontSize: "1.0625rem",
  },
  elements: {
    rootBox: "w-full",
    cardBox: "w-full shadow-none border-0 bg-transparent !overflow-visible",
    card: "w-full shadow-none border-0 bg-transparent p-0 !overflow-visible",
    header: "hidden",
    formButtonPrimary: "!bg-gold-500 !text-navy-900 hover:!bg-gold-400 !rounded-[14px] !font-bold !py-3.5 shadow-none",
    formFieldInput: "!rounded-xl !border-cream-300 !h-[52px]",
    socialButtonsBlockButton: "!rounded-[14px] !border-cream-300 !h-[52px] !text-navy-900",
    footerActionLink: "!text-gold-600 !font-semibold",
  },
} as const;
