let timer;

self.onmessage = event => {
  clearInterval(timer);
  const interval = event.data | 0;
  if (interval > 0) {
    timer = setInterval(() => self.postMessage(null), interval);
  }
};
