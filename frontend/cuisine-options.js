// First-login cuisine choices. Every code below is a cuisine tag that exists in the
// published restaurant catalog; tests/test_cuisine_options.py checks this against the data.
// The backend accepts at most 30 codes, and all options together use exactly 30.
const CUISINE_OPTIONS = Object.freeze([
  { label: "麵食", codes: ["noodles"] },
  { label: "日式・丼飯", codes: ["japanese", "rice_bowls"] },
  { label: "中式・港式・川味", codes: ["chinese", "cantonese", "sichuan"] },
  { label: "美式・炸雞・牛排", codes: ["american", "chicken", "fried_chicken", "steakhouse"] },
  { label: "早餐・早午餐", codes: ["breakfast", "brunch", "sandwich"] },
  { label: "東南亞", codes: ["thai", "vietnamese", "malaysian", "singaporean"] },
  { label: "台式小吃・滷味", codes: ["taiwanese", "braised_food"] },
  { label: "便當・自助餐", codes: ["bento", "buffet"] },
  { label: "義式", codes: ["italian"] },
  { label: "水餃・鍋貼", codes: ["dumplings"] },
  { label: "咖哩・印度", codes: ["curry", "indian"] },
  { label: "火鍋", codes: ["hotpot"] },
  { label: "韓式", codes: ["korean"] },
  { label: "咖啡・甜點・飲料", codes: ["coffee", "dessert", "drinks"] },
].map((option) => Object.freeze({ ...option, codes: Object.freeze(option.codes) })));

// An option counts as chosen when any of its codes is saved, so an older account that
// saved only "rice_bowls" sees 日式・丼飯 selected without "japanese" being added.
function cuisineOptionSelected(option, preferred) {
  return option.codes.some((code) => preferred.has(code));
}

// Returns a new set. Only the clicked option's codes change; every other saved code,
// including codes outside these options, is kept as it was.
function toggleCuisineOption(preferred, option) {
  const next = new Set(preferred);
  if (cuisineOptionSelected(option, preferred)) option.codes.forEach((code) => next.delete(code));
  else option.codes.forEach((code) => next.add(code));
  return next;
}

// Show first-login setup only to accounts that never saved preferences and never swiped,
// so skipping it and then using the app does not bring it back.
function needsCuisineOnboarding(me) {
  return me.preferences.preferred_budget === null
    && me.preferences.preferred_cuisines.length === 0
    && me.swipe_count === 0;
}
