// Google Maps walking directions for a restaurant card. Pure functions without DOM or URL APIs,
// so tests/test_navigation_links.py can run this file directly in a JavaScript engine.
//
// Destination priority, most specific first:
//   1. place_id           verified Google Place ID, sent with the branch text as a fallback label
//   2. business_place_id  Place ID from the business-page list (business-links.js), sent with
//                         the text destination that rules 3-5 would have chosen
//   3. branch_address     manually verified branch name and address (shared-address branches)
//   4. name_address       catalog name with a street address that has a house number
//   5. coordinates        OpenStreetMap coordinates, when there is no usable street address
//                         or research could not find the restaurant on Google Maps
// Google Maps routes to destination_place_id and uses the text only if it cannot find the ID.
// A name with a city-only address is never sent as text: Google would pick any branch in town.
// The origin is the exact coordinate the recommendation used; without a valid one it is
// omitted and Google Maps starts from its own current location. No default origin exists.

function navigationAddress(address) {
  if (typeof address !== "string") return null;
  const text = address.trim();
  if (!/\d+號/.test(text)) return null;
  return text
    .replace(/^\d{3,6}(?=[臺台])/, "")
    .replace(/(區)(?:[一-鿿]{1,3}里)?\d+鄰/, "$1");
}

function navigationFloor(address) {
  const match = typeof address === "string" && address.match(/(B\d+|地下\d*|[0-9一二三四五六七八九十]+)\s*樓/);
  // Ground floor needs no hint.
  return match && !["1", "一"].includes(match[1]) ? `${match[1]}樓` : null;
}

function validOrigin(origin) {
  const latitude = origin?.latitude;
  const longitude = origin?.longitude;
  return typeof latitude === "number" && typeof longitude === "number"
    && Number.isFinite(latitude) && Number.isFinite(longitude)
    && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180
    && !(latitude === 0 && longitude === 0);
}

function walkingDirections(card, origin = null, unlisted = null, businessPlaces = null) {
  const googleUnlisted = unlisted
    ?? (typeof GOOGLE_UNLISTED_RESTAURANTS === "undefined" ? new Set() : GOOGLE_UNLISTED_RESTAURANTS);
  const places = businessPlaces
    ?? (typeof VERIFIED_BUSINESS_PLACES === "undefined" ? new Map() : VERIFIED_BUSINESS_PLACES);
  const branch = card.navigation;
  const branchAddress = navigationAddress(branch?.address);
  const catalogAddress = navigationAddress(card.address);
  let destination;
  let method;
  let reason = null;
  if (branch?.branch_name && (branchAddress || branch.verified_google_place_id)) {
    destination = `${branch.branch_name}, ${branchAddress ?? branch.address}`;
    method = branch.verified_google_place_id ? "place_id" : "branch_address";
  } else if (card.name && catalogAddress && !googleUnlisted.has(card.id)) {
    destination = `${card.name}, ${catalogAddress}`;
    method = "name_address";
  } else {
    destination = `${card.latitude},${card.longitude}`;
    method = "coordinates";
    reason = catalogAddress ? "not_found_on_google" : "no_street_address";
  }
  // "" in the business list means "no Place ID", so only a non-empty ID counts.
  const businessPlaceId = method === "place_id" ? null : places.get(card.id) || null;
  const textMethod = method;
  if (businessPlaceId) {
    method = "business_place_id";
    reason = null;
  }
  const params = [["api", "1"]];
  const hasOrigin = validOrigin(origin);
  if (hasOrigin) params.push(["origin", `${origin.latitude},${origin.longitude}`]);
  params.push(["destination", destination], ["travelmode", "walking"]);
  if (method === "place_id") params.push(["destination_place_id", branch.verified_google_place_id]);
  if (businessPlaceId) params.push(["destination_place_id", businessPlaceId]);
  const query = params.map(([key, value]) => `${key}=${encodeURIComponent(value)}`).join("&");
  return {
    url: `https://www.google.com/maps/dir/?${query}`,
    method,
    textMethod,
    reason,
    hasOrigin,
    floor: navigationFloor(branch?.address ?? card.address),
  };
}
