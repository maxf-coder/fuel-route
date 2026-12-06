/* Fuel Route Planner front-end. No inline scripts, no third-party CDN. */
(function () {
  "use strict";

  var form = document.getElementById("route-form");
  var button = document.getElementById("submit");
  var errorBox = document.getElementById("error");
  var emptyBox = document.getElementById("empty");
  var summary = document.getElementById("summary");
  var stopsWrap = document.getElementById("stops-wrap");
  var stopsList = document.getElementById("stops");

  var csrfInput = document.querySelector("[name=csrfmiddlewaretoken]");
  var csrfToken = csrfInput ? csrfInput.value : "";

  var map = null;
  var layers = null;

  function money(value) {
    return "$" + Number(value).toFixed(2);
  }

  function amount(value, digits) {
    var places = typeof digits === "number" ? digits : 1;
    return Number(value).toLocaleString(undefined, {
      minimumFractionDigits: places,
      maximumFractionDigits: places,
    });
  }

  function duration(seconds) {
    var total = Math.round(Number(seconds) / 60);
    var hours = Math.floor(total / 60);
    var minutes = total % 60;
    return (hours ? hours + " h " : "") + minutes + " min";
  }

  function textBlock(lines) {
    var box = document.createElement("div");
    lines.forEach(function (line) {
      var row = document.createElement("p");
      row.textContent = line.text;
      row.style.margin = "0 0 2px";
      if (line.strong) {
        row.style.fontWeight = "600";
      }
      box.appendChild(row);
    });
    return box;
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  function setLoading(loading) {
    button.disabled = loading;
    button.textContent = loading ? "Planning…" : "Plan route";
  }

  function point(place, color, title) {
    if (!layers) {
      return;
    }
    L.circleMarker([place.lat, place.lon], {
      radius: 8,
      color: "#fff",
      weight: 2,
      fillColor: color,
      fillOpacity: 1,
    })
      .bindPopup(
        textBlock([
          { text: title, strong: true },
          { text: place.label || place.input },
        ])
      )
      .addTo(layers);
  }

  function stopMarker(stop, number) {
    if (!layers) {
      return;
    }
    L.circleMarker([stop.lat, stop.lon], {
      radius: 6,
      color: "#fff",
      weight: 2,
      fillColor: "#ea580c",
      fillOpacity: 1,
    })
      .bindPopup(
        textBlock([
          { text: number + ". " + stop.name, strong: true },
          { text: stop.city + ", " + stop.state },
          { text: money(stop.price) + "/gal · " + amount(stop.gallons) + " gal" },
          { text: money(stop.cost) + " · mile " + amount(stop.mile_marker, 0) },
        ])
      )
      .addTo(layers);
  }

  function stopItem(stop, number) {
    var item = document.createElement("li");
    var where = document.createElement("div");
    where.className = "where";
    where.textContent = number + ". " + stop.city + ", " + stop.state;
    var meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent =
      stop.name + " · " + money(stop.price) + "/gal · " +
      amount(stop.gallons) + " gal · " + money(stop.cost) +
      " · mile " + amount(stop.mile_marker, 0);
    item.appendChild(where);
    item.appendChild(meta);
    return item;
  }

  function initMap() {
    if (typeof window.L === "undefined") {
      showError("Map library could not load. The route is still calculated below.");
      return;
    }
    map = L.map("map").setView([39.5, -98.35], 4);

    // Esri World Street Map: free, keyless, and licensed for app use with
    // attribution. (OSM's volunteer servers block anonymous/localhost traffic
    // and CARTO's keyless raster tiles now return "API KEY REQUIRED".)
    var base = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}",
      {
        maxZoom: 19,
        attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
      }
    ).addTo(map);

    // One-time fallback if Esri is unreachable or blocked.
    var fellBack = false;
    base.on("tileerror", function () {
      if (fellBack) {
        return;
      }
      fellBack = true;
      map.removeLayer(base);
      L.tileLayer(
        "https://basemap.nationalmap.gov/arcgis/rest/services/USGSTopo/MapServer/tile/{z}/{y}/{x}",
        {
          maxZoom: 19,
          attribution: "Tiles &copy; USGS The National Map",
        }
      ).addTo(map);
    });

    layers = L.layerGroup().addTo(map);
  }

  function render(data) {
    if (layers) {
      layers.clearLayers();
      var routeLayer = L.geoJSON(data.route, {
        style: { color: "#2563eb", weight: 5, opacity: 0.85 },
      }).addTo(layers);

      point(data.start, "#16a34a", "Start");
      point(data.finish, "#dc2626", "Finish");
      data.fuel_stops.forEach(function (stop, index) {
        stopMarker(stop, index + 1);
      });

      map.fitBounds(routeLayer.getBounds(), { padding: [30, 30] });
    }

    document.getElementById("stat-distance").textContent =
      amount(data.distance_miles) + " mi";
    document.getElementById("stat-duration").textContent =
      duration(data.duration_seconds);
    document.getElementById("stat-total").textContent =
      amount(data.total_gallons) + " gal";
    document.getElementById("stat-purchased").textContent =
      amount(data.total_gallons_purchased) + " gal";
    document.getElementById("stat-cost").textContent = money(data.total_cost);
    document.getElementById("stat-stops").textContent = data.fuel_stops.length;

    stopsList.replaceChildren();
    data.fuel_stops.forEach(function (stop, index) {
      stopsList.appendChild(stopItem(stop, index + 1));
    });

    emptyBox.hidden = true;
    summary.hidden = false;
    stopsWrap.hidden = data.fuel_stops.length === 0;
  }

  async function onSubmit(event) {
    event.preventDefault();
    var start = document.getElementById("start").value.trim();
    var finish = document.getElementById("finish").value.trim();
    if (!start || !finish) {
      return;
    }

    errorBox.hidden = true;
    setLoading(true);
    try {
      var headers = { "Content-Type": "application/json" };
      if (csrfToken) {
        headers["X-CSRFToken"] = csrfToken;
      }
      var response = await fetch("/api/route/", {
        method: "POST",
        headers: headers,
        body: JSON.stringify({ start: start, finish: finish }),
      });
      var data = await response.json().catch(function () {
        return {};
      });
      if (!response.ok) {
        showError(data.detail || "Request failed (" + response.status + ").");
        return;
      }
      render(data);
    } catch (error) {
      showError("Network error: " + error.message);
    } finally {
      setLoading(false);
    }
  }

  form.addEventListener("submit", onSubmit);
  initMap();
})();
