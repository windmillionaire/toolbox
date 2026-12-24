/* Interactive Leaflet + OpenStreetMap pin/route viewer + Google/Apple Maps deep links. */

import {
  appleMapsDirectionsUrl,
  googleMapsDirectionsUrl,
  googleMapsSearchUrl,
} from "/static/travel_utils.js?v=6";

let activeMap = null;

export function googleMapsUrl(opts = {}) {
  return googleMapsSearchUrl(opts);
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
  destination: "#a84624",
  stay: "#1e4e79",
  food: "#9e5210",
  sight: "#1b6e3c",
  experience: "#7d2e5c",
  default: "#a84624",
};

function createNumberedDivIcon(L, order, color) {
  const safeNum = String(order).replace(/[^0-9A-Za-z]/g, "").slice(0, 3);
  const safeColor = /^#[0-9a-fA-F]{3,8}$/.test(String(color || "")) ? color : PIN_COLORS.default;
  return L.divIcon({
    className: "map-pin-numbered-wrap",
    html: `<span class="map-pin-numbered" style="background:${safeColor}">${safeNum}</span>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

function createStayDivIcon(L, color) {
  const safeColor = /^#[0-9a-fA-F]{3,8}$/.test(String(color || "")) ? color : PIN_COLORS.stay;
  return L.divIcon({
    className: "map-pin-stay-wrap",
    html: `<span class="map-pin-stay" style="background:${safeColor}" aria-hidden="true">H</span>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
    popupAnchor: [0, -14],
  });
}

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
        color: line.color || "#a84624",
        weight: 3.5,
        opacity: 0.82,
        dashArray: line.dashed ? "6 6" : undefined,
      }).addTo(map);
    }
  }

  for (const pt of valid) {
    const color = pt.color || PIN_COLORS[pt.kind] || PIN_COLORS.default;
    let marker;
    if (pt.order !== undefined && pt.order !== null && pt.order !== "") {
      marker = L.marker([pt.lat, pt.lng], {
        icon: createNumberedDivIcon(L, pt.order, color),
        zIndexOffset: 200,
      }).addTo(map);
    } else if (pt.kind === "stay" && pt.primary) {
      marker = L.marker([pt.lat, pt.lng], {
        icon: createStayDivIcon(L, color),
        zIndexOffset: 300,
      }).addTo(map);
    } else {
      marker = L.circleMarker([pt.lat, pt.lng], {
        radius: pt.primary ? 9 : 7,
        fillColor: color,
        color: "#ffffff",
        weight: 2,
        opacity: 1,
        fillOpacity: 0.92,
      }).addTo(map);
    }

    const pop = document.createElement("div");
    pop.className = "map-popup";
    const title = document.createElement("strong");
    title.textContent = pt.order ? `#${pt.order} · ${pt.label || "Place"}` : (pt.label || "Place");
    pop.append(title);
    if (pt.subtitle) {
      const sub = document.createElement("div");
      sub.textContent = pt.subtitle;
      pop.append(sub);
    }
    if (pt.legDistanceLabel) {
      const dist = document.createElement("div");
      dist.className = "map-popup-dist";
      dist.textContent = pt.legDistanceLabel;
      pop.append(dist);
    }
    if (pt.address) {
      const addr = document.createElement("div");
      addr.className = "map-popup-addr";
      addr.textContent = pt.address;
      pop.append(addr);
    }

    const linksWrap = document.createElement("div");
    linksWrap.className = "map-popup-links";
    const dirUrl = googleMapsDirectionsUrl({ name: pt.label, address: pt.address, lat: pt.lat, lng: pt.lng });
    const appleUrl = appleMapsDirectionsUrl({ name: pt.label, address: pt.address, lat: pt.lat, lng: pt.lng });
    const searchUrl = googleMapsSearchUrl({ name: pt.label, address: pt.address, lat: pt.lat, lng: pt.lng });
    if (dirUrl) {
      const a = document.createElement("a");
      a.href = dirUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "Directions ↗";
      linksWrap.append(a);
    }
    if (appleUrl) {
      const a = document.createElement("a");
      a.href = appleUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "Apple Maps ↗";
      linksWrap.append(a);
    }
    if (searchUrl) {
      const a = document.createElement("a");
      a.href = searchUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = "Google Maps ↗";
      linksWrap.append(a);
    }
    if (linksWrap.childElementCount) pop.append(linksWrap);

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
