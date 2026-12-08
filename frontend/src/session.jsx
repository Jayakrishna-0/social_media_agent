import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, setBrand, store } from "./api.js";

/* Who is logged in, the brands they own and the one currently selected.
   Screens are remounted (key = brandId) when the brand changes, so they simply reload their data. */
const SessionContext = createContext(null);
export const useSession = () => useContext(SessionContext);

export function SessionProvider({ user, children }) {
  const [brands, setBrands] = useState([]);
  const [brandId, setBrandId] = useState(null);
  const [feedCount, setFeedCount] = useState(0);
  const storeKey = `sps_brand_${user?.user_id || ""}`;

  const pick = (list, wanted) => {
    const found = (id) => list.find((b) => b.brand_id === id) || null;
    const chosen = found(wanted) || found(store.get(storeKey)) || list.find((b) => b.is_default) || list[0] || null;
    const id = chosen ? chosen.brand_id : null;
    setBrand(id); // sent as X-Brand-Id from now on
    setBrandId(id);
    return id;
  };

  /* Reload the brand list (call after creating, editing or deleting a brand). Returns the list. */
  const reloadBrands = useCallback(async (wanted = brandId) => {
    let list = [];
    try { list = await api("/api/brands"); } catch { /* none yet */ }
    setBrands(list);
    pick(list, wanted);
    return list;
  }, [brandId, storeKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const switchBrand = useCallback((id) => {
    if (!brands.some((b) => b.brand_id === id) || id === brandId) return;
    store.set(storeKey, id, true);
    setBrand(id);
    setBrandId(id);
  }, [brands, brandId, storeKey]);

  const refreshStatus = useCallback(async () => {
    try {
      const status = await api("/api/agent/status");
      setFeedCount(status.feed_count || 0);
      return status;
    } catch { return null; }
  }, []);

  const value = useMemo(() => {
    const byId = (id) => brands.find((b) => b.brand_id === id) || null;
    const fallback = brands.find((b) => b.is_default) || brands[0] || null;
    return {
      user, brands, brandId, brand: byId(brandId), feedCount,
      reloadBrands, switchBrand, refreshStatus,
      brandOf: (record) => byId(record?.brand_id) || fallback, // the brand a post belongs to
    };
  }, [user, brands, brandId, feedCount, reloadBrands, switchBrand, refreshStatus]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

/* "#feed", "#create"... as a React value */
export function useHashRoute(valid, fallback = "dashboard") {
  const read = () => {
    const name = (window.location.hash.replace("#", "") || fallback).split("?")[0];
    return valid.includes(name) ? name : fallback;
  };
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return route;
}
