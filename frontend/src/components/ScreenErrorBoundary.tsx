// A screen that throws while drawing unmounts to nothing, which on the phone reads as a
// black screen with no way to tell why (owner 2026-12-27, the Location screen). This
// catches it and says so in words, with a retry, so the owner can report what broke.

import { Component, type ReactNode } from "react";

interface Props {
  /** The screen's name, as the owner knows it: "Location". */
  name: string;
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ScreenErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error): void {
    console.error(`${this.props.name} screen failed`, error);
  }

  render(): ReactNode {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <main className="screen-body screen-error" role="alert">
        <p>The {this.props.name} screen hit an error and couldn't open.</p>
        <p className="screen-error-detail">{error.message || String(error)}</p>
        <button type="button" className="lr-btn" onClick={() => this.setState({ error: null })}>
          Try again
        </button>
      </main>
    );
  }
}
