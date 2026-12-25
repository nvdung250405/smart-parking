import { Component, type ReactNode } from "react";
import { StatePanel } from "./StatePanel";

export interface ErrorBoundaryProps {
  children: ReactNode;
  resetKey?: string | undefined;
  onNavigateHome?: (() => void) | undefined;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  public override state: ErrorBoundaryState = {
    hasError: false,
    errorMessage: "",
  };

  public static getDerivedStateFromError(error: unknown): ErrorBoundaryState {
    const message =
      error instanceof Error && error.message
        ? error.message
        : "Đã xảy ra lỗi hiển thị không mong muốn.";
    return {
      hasError: true,
      errorMessage: message,
    };
  }

  public override componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, errorMessage: "" });
    }
  }

  private readonly handleRetry = (): void => {
    this.setState({ hasError: false, errorMessage: "" });
  };

  public override render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <StatePanel
        variant="error"
        title="Đã xảy ra lỗi hiển thị"
        description={this.state.errorMessage}
        action={
          <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap", justifyContent: "center" }}>
            <button
              type="button"
              className="btn btn--primary"
              onClick={this.handleRetry}
            >
              Thử tải lại
            </button>
            {this.props.onNavigateHome ? (
              <button
                type="button"
                className="btn"
                onClick={() => {
                  this.setState({ hasError: false, errorMessage: "" });
                  this.props.onNavigateHome?.();
                }}
              >
                Về Giám sát trực tiếp
              </button>
            ) : null}
          </div>
        }
      />
    );
  }
}
