// Location decisions for recommendations. Pure functions without DOM APIs, so
// tests/test_navigation_links.py can run this file directly in a JavaScript engine.

const GPS_OPTIONS = Object.freeze({ enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
const GPS_MAX_AGE_MS = 10 * 60 * 1000;
const GPS_LOW_ACCURACY_METERS = 100;
const GEOLOCATION_ERRORS = Object.freeze({
  1: "定位權限遭拒絕。請在瀏覽器設定允許此網站使用位置，或手動輸入座標。",
  2: "目前無法取得位置。請確認裝置定位已開啟，或手動輸入座標。",
  3: "定位逾時。請移到訊號較好的地方再試，或手動輸入座標。",
});
const GPS_STALE_MESSAGE = "GPS 位置已超過 10 分鐘，請重新定位或手動輸入座標。";

function gpsFix(position) {
  const { latitude, longitude, accuracy } = position.coords;
  return { latitude, longitude, accuracy, timestamp: position.timestamp, source: "gps" };
}

function geolocationFailureMessage(error) {
  return GEOLOCATION_ERRORS[error?.code] ?? "定位失敗，請手動輸入座標。";
}

function manualFix(latitude, longitude, now) {
  return { latitude, longitude, accuracy: null, timestamp: now, source: "manual" };
}

// The origin for a new recommendation is exactly the coordinates being submitted. A GPS fix
// counts only while it still matches them and is fresh; edited coordinates count as manual.
// Returns { origin } or { error }; there is no default origin.
function recommendationOrigin(fix, latitude, longitude, now) {
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)
      || Math.abs(latitude) > 90 || Math.abs(longitude) > 180) {
    return { error: "請輸入有效的緯度與經度，或使用 GPS 定位。" };
  }
  if (!fix || fix.latitude !== latitude || fix.longitude !== longitude) {
    return { origin: manualFix(latitude, longitude, now) };
  }
  if (fix.source === "gps" && now - fix.timestamp > GPS_MAX_AGE_MS) return { error: GPS_STALE_MESSAGE };
  return { origin: { ...fix } };
}
