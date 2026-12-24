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
      ! {message}
    </p>
  );
}
