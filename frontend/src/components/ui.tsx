import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { type ClassValue, clsx } from "clsx";
import { X } from "lucide-react";
import { type ComponentProps, type ReactNode, useEffect, useRef } from "react";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

// shadcn/ui Button pattern, with local variants.
const button = cva("button", {
  variants: {
    variant: {
      primary: "primary",
      outline: "outline",
      ghost: "ghost",
      quiet: "quiet",
    },
    size: { normal: "", icon: "icon-button", small: "small-button" },
  },
  defaultVariants: { variant: "outline", size: "normal" },
});

export function Button({
  className,
  variant,
  size,
  asChild,
  type,
  ...props
}: ComponentProps<"button"> &
  VariantProps<typeof button> & { asChild?: boolean }) {
  const Component = asChild ? Slot : "button";
  return (
    <Component
      className={cn(button({ variant, size }), className)}
      type={asChild ? undefined : (type ?? "button")}
      {...props}
    />
  );
}

export function Modal({
  title,
  children,
  close,
}: {
  title: string;
  children: ReactNode;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  return (
    <dialog
      className="modal"
      ref={dialog}
      onCancel={close}
      aria-label={title}
      onClick={(event) => {
        if (event.target === event.currentTarget) {
          const rect = event.currentTarget.getBoundingClientRect();
          if (
            event.clientX < rect.left ||
            event.clientX > rect.right ||
            event.clientY < rect.top ||
            event.clientY > rect.bottom
          )
            close();
        }
      }}
    >
      <div className="modal-heading">
        <h2>{title}</h2>
        <Button
          variant="ghost"
          size="icon"
          onClick={close}
          aria-label="Закрыть"
        >
          <X size={19} />
        </Button>
      </div>
      {children}
    </dialog>
  );
}
