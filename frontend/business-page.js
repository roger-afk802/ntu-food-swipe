// "Google Maps 查看店家" link for the swipe card: only restaurants listed in
// business-links.js get one. This is separate from walking navigation (navigation.js)
// and never replaces it.
function businessPageURL(card) {
  const name = typeof card?.name === "string" ? card.name.trim() : "";
  const address = typeof card?.address === "string" ? card.address.trim() : "";
  const placeId = typeof VERIFIED_BUSINESS_PLACES === "undefined" ? undefined
    : VERIFIED_BUSINESS_PLACES.get(card?.id);
  if (typeof placeId !== "string" || !name) return null;
  // "" means no Place ID: search by name and address, never by address or coordinates alone.
  if (!placeId && !address) return null;
  const url = "https://www.google.com/maps/search/?api=1&query="
    + encodeURIComponent(address ? `${name} ${address}` : name);
  // With a Place ID, Google Maps opens it and uses the query only as a fallback.
  return placeId ? `${url}&query_place_id=${encodeURIComponent(placeId)}` : url;
}
