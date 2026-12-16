export function createInFlightRequest<T>(load: (signal: AbortSignal, force: boolean) => Promise<T>) {
  type Flight = { controller: AbortController; promise: Promise<T>; readers: number };
  let active: Flight | undefined;

  return (signal?: AbortSignal, force = false): Promise<T> => {
    if (signal?.aborted) return Promise.reject(signal.reason);
    if (!active || force) {
      const controller = new AbortController();
      const promise = load(controller.signal, force).finally(() => {
        if (active?.controller === controller) active = undefined;
      });
      active = { controller, promise, readers: 0 };
    }
    const flight = active;
    flight.readers++;
    if (!signal) return flight.promise;

    // Each consumer owns its wait. Cancel the transport only after its last
    // consumer leaves, and allow a replacement read before abort settles.
    return new Promise<T>((resolve, reject) => {
      const abort = () => {
        if (--flight.readers === 0) {
          if (active === flight) active = undefined;
          flight.controller.abort(signal.reason);
        }
        reject(signal.reason);
      };
      signal.addEventListener("abort", abort, { once: true });
      flight.promise.then(
        value => { signal.removeEventListener("abort", abort); resolve(value); },
        error => { signal.removeEventListener("abort", abort); reject(error); },
      );
    });
  };
}
