import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SCAN_WATCH_MS } from "@/lib/inbox";
import { useScanWatch } from "./use-scan-watch";

describe("useScanWatch", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("watches for two minutes after a scan is asked for, then stops on its own", () => {
    const { result } = renderHook(() => useScanWatch());
    expect(result.current.watching).toBe(false);

    act(() => result.current.start());
    expect(result.current.watching).toBe(true);

    act(() => vi.advanceTimersByTime(SCAN_WATCH_MS - 1));
    expect(result.current.watching).toBe(true);
    act(() => vi.advanceTimersByTime(1));
    expect(result.current.watching).toBe(false);
  });

  it("stops at once when told to", () => {
    const { result } = renderHook(() => useScanWatch());
    act(() => result.current.start());

    act(() => result.current.stop());

    expect(result.current.watching).toBe(false);
  });

  it("starts the two minutes again when another scan is asked for", () => {
    const { result } = renderHook(() => useScanWatch());
    act(() => result.current.start());
    act(() => vi.advanceTimersByTime(SCAN_WATCH_MS / 2));

    act(() => result.current.start());
    act(() => vi.advanceTimersByTime(SCAN_WATCH_MS - 1));

    expect(result.current.watching).toBe(true);
  });

  it("clears its timer when the component goes", () => {
    const setTimer = vi.spyOn(globalThis, "setTimeout");
    const clearTimer = vi.spyOn(globalThis, "clearTimeout");
    const { result, unmount } = renderHook(() => useScanWatch());
    act(() => result.current.start());
    const watchTimer = setTimer.mock.results[
      setTimer.mock.calls.findIndex(([, ms]) => ms === SCAN_WATCH_MS)
    ]?.value as ReturnType<typeof setTimeout> | undefined;
    expect(watchTimer).toBeDefined();
    expect(clearTimer).not.toHaveBeenCalledWith(watchTimer);

    unmount();

    expect(clearTimer).toHaveBeenCalledWith(watchTimer);
  });
});
