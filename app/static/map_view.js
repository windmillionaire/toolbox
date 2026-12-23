/* Interactive Leaflet + OpenStreetMap pin/route viewer + Google Maps deep links. */

let activeMap = null;

export function googleMapsUrl({ name = "", address = "", lat = null, lng = null } = {}) {
  if (typeof lat === "number" && typeof lng === "number" && !Number.isNaN(lat) && !Number.isNaN(lng)) {
    const q = name ? `${name} ${lat},${lng}` : `${lat},${lng}`;
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(q)}`;
  }
  const query = [name, address].filter(Boolean).join(", ");
  if (!query) return "";
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(query)}`;
}

export function destroyMap() {
  if (activeMap) {
    try {
      activeMap.remove();
    } catch {
      // ignore
    }
    activeMap = null;
  }
}

export function invalidateMapSize() {
  if (activeMap) {
    setTimeout(() => {
      try {
        activeMap?.invalidateSize();
      } catch {
        // ignore
      }
    }, 60);
  }
}

const PIN_COLORS = {
  destination: "#175c55",
  stay: "#b85c2b",
  food: "#c2410c",
  sight: "#1d4ed8",
  experience: "#7c3aed",
  default: "#175c55",
};

export function renderLeafletMap(container, points, { polylines = [] } = {}) {
  destroyMap();
  container.replaceChildren();

  const valid = (points || []).filter(
    (p) => typeof p.lat === "number" && typeof p.lng === "number" && !Number.isNaN(p.lat) && !Number.isNaN(p.lng),
  );

  if (!valid.length) {
    const empty = document.createElement("div");
    empty.className = "map-empty";
    empty.textContent = "No coordinates on these items yet — ask the AI to include coordinates or add lat/lng on an option.";
    container.append(empty);
    return;
  }

  if (typeof window.L === "undefined") {
    const fallback = document.createElement("div");
    fallback.className = "map-empty";
    fallback.textContent = "Map tiles unavailable right now. Use the Google Maps links on each card.";
    container.append(fallback);
    return;
  }

  const canvas = document.createElement("div");
  canvas.className = "leaflet-canvas";
  container.append(canvas);

  const L = window.L;
  const map = L.map(canvas, { scrollWheelZoom: false });
  activeMap = map;

  L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 18,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  const bounds = [];

  for (const line of polylines || []) {
    const coords = (line.coords || []).filter(
      (c) => Array.isArray(c) && typeof c[0] === "number" && typeof c[1] === "number",
    );
    if (coords.length >= 2) {
      L.polyline(coords, {
        color: line.color || "#175c55",
        weight: 3,
        opacity: 0.75,
        dashArray: line.dashed ? "6 6" : undefined,
      }).addTo(map);
    }
  }

  for (const pt of valid) {
    const color = PIN_COLORS[pt.kind] || PIN_COLORS.default;
    const marker = L.circleMarker([pt.lat, pt.lng], {
      radius: pt.primary ? 9 : 7,
      fillColor: color,
      color: "#ffffff",
      weight: 2,
      opacity: 1,
      fillOpacity: 0.92,
    }).addTo(map);

    const pop = document.createElement("div");
    pop.className = "map-popup";
    const title = document.createElement("strong");
    title.textContent = pt.label || "Place";
    pop.append(title);
    if (pt.subtitle) {
      const sub = document.createElement("div");
      sub.textContent = pt.subtitle;
      pop.append(sub);
    }
    const gurl = googleMapsUrl({ name: pt.label, address: pt.address, lat: pt.lat, lng: pt.lng });
    if (gurl) {
      const link = document.createElement("a");
      link.href = gurl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open in Google Maps ↗";
      pop.append(link);
    }
    marker.bindPopup(pop);
    bounds.push([pt.lat, pt.lng]);
  }

  if (bounds.length === 1) {
    map.setView(bounds[0], 13);
  } else {
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
  }

  // Handle layout settling inside flex panes
  setTimeout(() => {
    try {
      map.invalidateSize();
    } catch {
      // ignore
    }
  }, 80);
}
