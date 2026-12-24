import { Component, type ReactNode } from "react";

// A screen that fails to draw shows this instead of leaving the whole app blank.
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="panel rounded-2xl p-6">
        <h1 className="font-display text-xl font-bold text-slate-100">This screen could not be shown</h1>
        <p className="mt-1 text-[13px] text-slate-400">
          Your data is safe. Open another screen from the menu, or reload the page. If it keeps happening, the browser console says why.
        </p>
        <button type="button" className="secondary-button mt-4" onClick={() => window.location.reload()}>
          Reload the page
        </button>
      </div>
    );
  }
}
