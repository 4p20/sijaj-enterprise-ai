import React from "react";

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, message: error.message || "Unexpected rendering error" };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen bg-canvas text-txtprimary flex items-center justify-center p-6">
          <div className="w-full max-w-md bg-surface border border-subtle rounded-lg p-6 space-y-4">
            <div className="text-sm font-medium text-[#EF4444]">SIYAJ Runtime Boundary</div>
            <p className="text-xs text-txtsecondary font-mono break-words">{this.state.message}</p>
            <button
              onClick={() => window.location.reload()}
              className="px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext"
            >
              Reload Application
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
