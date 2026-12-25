/* IndexedDB offline/asleep review queue for Language Lab PWA. */
const DB_NAME = "language-lab-offline-v1";
const STORE_NAME = "pending_reviews";

function openDb() {
  return new Promise((resolve, reject) => {
    if (!("indexedDB" in window)) {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME, { keyPath: "client_review_id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export async function enqueuePendingReview(item) {
  const db = await openDb();
  const record = {
    client_review_id: item.client_review_id || `rev_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    card_id: String(item.card_id || ""),
    grade: Number(item.grade || 3),
    elapsed_ms: Number(item.elapsed_ms || 0),
    speaking_attempt_id: String(item.speaking_attempt_id || ""),
    reviewed_at: item.reviewed_at || new Date().toISOString(),
  };
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).put(record);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  return record;
}

export async function listPendingReviews() {
  try {
    const db = await openDb();
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readonly");
      const req = tx.objectStore(STORE_NAME).getAll();
      req.onsuccess = () => {
        const items = req.result || [];
        items.sort((a, b) => String(a.reviewed_at).localeCompare(String(b.reviewed_at)));
        resolve(items);
      };
      req.onerror = () => reject(req.error);
    });
  } catch {
    return [];
  }
}

export async function removePendingReview(clientReviewId) {
  const db = await openDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).delete(clientReviewId);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

export async function clearPendingReviews() {
  try {
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE_NAME, "readwrite");
      tx.objectStore(STORE_NAME).clear();
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  } catch {
    // Ignore when IndexedDB unavailable
  }
}

export async function checkServerAwake(timeoutMs = 2500) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const resp = await fetch("/healthz", {
      method: "GET",
      cache: "no-store",
      redirect: "manual",
      signal: ctrl.signal,
    });
    if (resp.type === "opaqueredirect" || resp.status !== 200) return false;
    const data = await resp.json().catch(() => null);
    return Boolean(data && data.ok === true);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}
