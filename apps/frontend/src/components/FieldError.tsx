import { AlertCircle } from "lucide-react";

export interface FieldErrorProps {
  id?: string;
  message?: string | null | undefined;
}

export function FieldError({ id, message }: FieldErrorProps) {
  if (!message) {
    return null;
  }
  return (
    <p id={id} className="field-error" role="alert">
      <AlertCircle size={14} aria-hidden="true" />
      <span>{message}</span>
    </p>
  );
}
