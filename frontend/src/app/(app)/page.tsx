"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { motion, useReducedMotion } from "framer-motion";
import { MapPin, Sprout, Plus, Leaf, Copy, Check, User as UserIcon } from "lucide-react";
import api from "@/lib/axios";
import { useAuth } from "@/context/AuthContext";
import EnvironmentalPanel from "@/components/dashboard/EnvironmentalPanel";
import RewardWidget from "@/components/dashboard/RewardWidget";
import PlantPortfolioPanel from "@/components/dashboard/PlantPortfolioPanel";
import DrivesPanel from "@/components/dashboard/DrivesPanel";
import NewsFeedPanel from "@/components/dashboard/NewsFeedPanel";
import { fadeUp } from "@/lib/motion";
import { getThingSpeakChannelId, getThingSpeakReadApiKey } from "@/lib/thingspeak";

export default function Dashboard() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  const { user } = useAuth();
  const shouldReduce = useReducedMotion();
  const [greeting, setGreeting] = useState("Welcome back");
  const [copiedId, setCopiedId] = useState(false);
  // Remember the last position so background refreshes keep using it.
  const coordsRef = useRef<{ lat: number; lng: number } | null>(null);

  const copyUserId = () => {
    const idToCopy = user?.id || user?.email || "";
    if (idToCopy) {
      navigator.clipboard
        .writeText(idToCopy)
        .then(() => {
          setCopiedId(true);
          setTimeout(() => setCopiedId(false), 2000);
        })
        .catch(() => {});
    }
  };

  useEffect(() => {
    const hr = new Date().getHours();
    setGreeting(hr >= 5 && hr < 12 ? "Good morning" : hr >= 12 && hr < 17 ? "Good afternoon" : "Good evening");
  }, []);

  const fetchDashboard = (lat?: number, lng?: number) => {
    let url = "/dashboard";
    if (lat !== undefined && lng !== undefined) {
      coordsRef.current = { lat, lng };
    }
    if (coordsRef.current) {
      url += `?lat=${coordsRef.current.lat}&lng=${coordsRef.current.lng}`;
    }

    setLoading(true);
    api.get(url)
      .then((res) => {
        setData(res.data);
      })
      .catch((err) => {
        console.error("Dashboard fetch error:", err);
      })
      .finally(() => {
        setLoading(false);
      });
  };

  useEffect(() => {
    if (navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          fetchDashboard(pos.coords.latitude, pos.coords.longitude);
        },
        () => {
          fetchDashboard();
        },
        { timeout: 5000 }
      );
    } else {
      fetchDashboard();
    }

    const fetchThingSpeakDirectly = async () => {
      try {
        const channelId = getThingSpeakChannelId();
        const savedKey = getThingSpeakReadApiKey();
        // No sensor channel configured: nothing to poll.
        if (!channelId) return;
        const tsRes = await fetch(
          `https://api.thingspeak.com/channels/${encodeURIComponent(channelId)}/feeds/last.json?api_key=${encodeURIComponent(savedKey)}`
        );
        if (!tsRes.ok) return;
        const feed = await tsRes.json();
        if (feed && (feed.field1 !== undefined || feed.field2 !== undefined)) {
          const num = (v: unknown) => {
            const n = parseFloat(String(v));
            return Number.isFinite(n) ? n : undefined;
          };
          const aqi = num(feed.field1);
          // Without a real AQI reading there is nothing trustworthy to show.
          if (aqi === undefined) return;
          const co_ppm = num(feed.field2);
          const methane_ppm = num(feed.field3);
          const lpg_ppm = num(feed.field4);
          const buzzer_active = String(feed.field5) === "1" || aqi > 140;

          const hwData = {
            connected: true,
            source: "thingspeak",
            channel_id: channelId,
            entry_id: feed.entry_id,
            device_id: `ESP32 ThingSpeak (Ch #${channelId})`,
            aqi: Math.round(aqi),
            co_ppm: co_ppm,
            mq7_co: co_ppm,
            methane_ppm: methane_ppm,
            co2_ppm: methane_ppm,
            mq135_co2: methane_ppm,
            lpg_ppm: lpg_ppm,
            smoke_ppm: lpg_ppm,
            mq2_smoke: lpg_ppm,
            buzzer_status: String(feed.field5 || "0"),
            buzzer_active: buzzer_active,
            timestamp: feed.created_at ? Math.floor(new Date(feed.created_at).getTime() / 1000) : Math.floor(Date.now() / 1000)
          };

          setData((prev: any) => {
            if (!prev) return prev;
            const currentEnv = prev.environment?.data || {};
            const currentEntryId = currentEnv.hardware?.entry_id ?? 0;
            // Only update if this is a newer ThingSpeak entry
            if (feed.entry_id && feed.entry_id <= currentEntryId) return prev;
            return {
              ...prev,
              environment: {
                ...prev.environment,
                data: {
                  ...currentEnv,
                  aqi: Math.round(aqi),
                  hardware: hwData
                }
              }
            };
          });
        }
      } catch (err) {
        console.warn("Direct ThingSpeak fetch error:", err);
      }
    };

    // 1. Primary: direct ThingSpeak poll every 15s (ESP32 uploads every ~30s)
    //    This always runs regardless of backend status — never blocked by stale cache
    fetchThingSpeakDirectly(); // immediate on mount
    const thingspeakInterval = setInterval(fetchThingSpeakDirectly, 15000);

    // 2. Secondary: backend hardware endpoint every 15s
    //    If backend has NEWER data (e.g. from MQTT push) it wins; otherwise ignored
    const backendHardwareInterval = setInterval(() => {
      api.get("/environment/hardware")
        .then((res) => {
          if (res.data && res.data.aqi !== undefined && res.data.connected) {
            setData((prev: any) => {
              if (!prev) return prev;
              const currentEnv = prev.environment?.data || {};
              const currentEntryId = currentEnv.hardware?.entry_id ?? 0;
              const backendEntryId = res.data.entry_id ?? 0;
              // Only override if backend has a newer entry
              if (backendEntryId && backendEntryId <= currentEntryId) return prev;
              return {
                ...prev,
                environment: {
                  ...prev.environment,
                  data: {
                    ...currentEnv,
                    aqi: res.data.aqi ?? currentEnv.aqi,
                    hardware: res.data
                  }
                }
              };
            });
          }
        })
        .catch(() => { /* silently ignore — ThingSpeak direct poll is primary */ });
    }, 15000);

    // 3. Full dashboard refresh every 30s (background data — plants, rewards, etc.)
    const fullDashboardInterval = setInterval(() => {
      api.get("/dashboard", coordsRef.current ? { params: coordsRef.current } : undefined)
        .then((res) => {
          setData((prev: any) => {
            if (!prev) return res.data;
            // Preserve live hardware data from ThingSpeak — don't overwrite with stale backend snapshot
            const liveHardware = prev.environment?.data?.hardware;
            const merged = { ...res.data };
            if (liveHardware && merged.environment?.data) {
              const backendAge = Math.floor(Date.now() / 1000) - (liveHardware.timestamp ?? 0);
              if (backendAge < 120) {
                // Keep ThingSpeak hardware data if it's fresher than 2 minutes
                merged.environment = {
                  ...merged.environment,
                  data: {
                    ...merged.environment.data,
                    aqi: liveHardware.aqi ?? merged.environment.data.aqi,
                    hardware: liveHardware
                  }
                };
              }
            }
            return merged;
          });
        })
        .catch((err) => {
          console.error("Live dashboard refresh error:", err);
        });
    }, 30000);

    // 4. SSE real-time push stream (instantly updates when ESP32 publishes to ThingSpeak via MQTT)
    let eventSource: EventSource | null = null;
    try {
      const baseUrl = api.defaults.baseURL || "";
      if (typeof window !== "undefined" && window.EventSource) {
        eventSource = new EventSource(`${baseUrl}/environment/stream`);
        eventSource.onmessage = (event) => {
          try {
            const hw = JSON.parse(event.data);
            if (hw && hw.aqi !== undefined) {
              setData((prev: any) => {
                if (!prev) return prev;
                const currentEnv = prev.environment?.data || {};
                return {
                  ...prev,
                  environment: {
                    ...prev.environment,
                    data: {
                      ...currentEnv,
                      aqi: hw.aqi ?? currentEnv.aqi,
                      hardware: hw
                    }
                  }
                };
              });
            }
          } catch {}
        };
      }
    } catch {}

    return () => {
      clearInterval(thingspeakInterval);
      clearInterval(backendHardwareInterval);
      clearInterval(fullDashboardInterval);
      if (eventSource) {
        eventSource.close();
      }
    };
  }, []);

  const displayName = data?.user?.full_name?.split(" ")[0] ?? user?.name ?? "Explorer";
  const displayLat = data?.user?.location_lat ?? 0.00;
  const displayLng = data?.user?.location_lng ?? 0.00;

  return (
    <div className="space-y-6">
      {/* Header */}
      <motion.header
        variants={fadeUp}
        initial={shouldReduce ? "visible" : "hidden"}
        animate="visible"
        className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-5 bg-white/80 border border-sage/40 rounded-2xl p-6 shadow-card backdrop-blur-sm relative overflow-hidden"
      >
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-display text-2xl sm:text-3xl font-semibold text-canopy tracking-tight">
              {greeting}, {displayName}
            </h1>
            {user && (
              <button
                onClick={copyUserId}
                className="bg-parchment/60 hover:bg-parchment border border-sage/30 text-canopy/80 text-xs font-mono px-2.5 py-0.5 rounded-full flex items-center gap-1.5 transition-colors"
                title="Copy your ID to share with an organization"
              >
                <UserIcon size={11} className="text-fern" />
                <span>ID: {user.email || user.id?.substring(0, 8)}</span>
                {copiedId ? <Check size={11} className="text-fern" /> : <Copy size={11} className="text-canopy/40" />}
                {copiedId && <span className="text-[10px] text-fern font-sans font-bold">Copied!</span>}
              </button>
            )}
          </div>
          <p className="text-canopy/60 text-xs sm:text-sm flex items-center gap-2 font-medium">
            <span className="flex items-center gap-1 text-fern">
              <MapPin size={14} />
              {displayLat !== 0 ? `${Math.abs(displayLat).toFixed(4)}°${displayLat >= 0 ? "N" : "S"}, ${Math.abs(displayLng).toFixed(4)}°${displayLng >= 0 ? "E" : "W"}` : "Location not set"}
            </span>
            <button
              onClick={() => {
                if (navigator.geolocation) {
                  navigator.geolocation.getCurrentPosition((pos) => {
                    fetchDashboard(pos.coords.latitude, pos.coords.longitude);
                  });
                }
              }}
              className="text-[11px] text-fern hover:underline font-semibold"
            >
              Use my location
            </button>
          </p>
        </div>

        {/* Quick Eco Impact Metric Pills */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="bg-sage/10 border border-sage/30 rounded-xl px-3.5 py-2 flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-lg bg-fern/10 text-fern flex items-center justify-center font-bold">
              <Leaf size={16} />
            </div>
            <div>
              <p className="text-[10px] uppercase font-semibold text-canopy/50 tracking-wider">Registered Plants</p>
              <p className="font-display text-sm font-bold text-canopy">{data?.plants?.data?.length ?? 0} {(data?.plants?.data?.length ?? 0) === 1 ? "plant" : "plants"}</p>
            </div>
          </div>


          {/* Action Buttons */}
          <div className="flex flex-wrap items-center gap-2">
            <motion.button
              whileTap={shouldReduce ? undefined : { scale: 0.97 }}
              onClick={() => router.push("/recommendations")}
              className="flex items-center gap-2 bg-sage/20 border border-sage/40 hover:border-fern/50 text-canopy hover:text-fern px-4 py-2.5 rounded-xl text-xs font-semibold transition-all shadow-sm"
            >
              <Sprout size={14} />
              Plant Recommendations
            </motion.button>
            
            <motion.button
              whileTap={shouldReduce ? undefined : { scale: 0.97 }}
              onClick={() => router.push("/plants?register=true")}
              className="flex items-center gap-2 bg-fern hover:bg-forest text-parchment px-4 py-2.5 rounded-xl text-xs font-semibold transition-all shadow-md shadow-fern/20"
            >
              <Plus size={14} />
              Register Plant
            </motion.button>
          </div>
        </div>
      </motion.header>

      {/* Grid container */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Environmental Overview */}
        <div className="lg:col-span-8">
          <EnvironmentalPanel
            stale={data?.environment?.stale ?? false}
            data={data?.environment?.data ?? null}
            loading={loading}
          />
        </div>

        {/* Reward widget */}
        <div className="lg:col-span-4">
          <RewardWidget
            stale={data?.rewards?.stale ?? false}
            data={data?.rewards?.data ?? null}
            loading={loading}
          />
        </div>

        {/* Plant portfolio */}
        <div className="lg:col-span-12">
          <PlantPortfolioPanel
            stale={data?.plants?.stale ?? false}
            data={data?.plants?.data ?? null}
            loading={loading}
          />
        </div>

        {/* Drives Panel */}
        <div className="lg:col-span-7">
          <DrivesPanel
            stale={data?.drives?.stale ?? false}
            data={data?.drives?.data ?? null}
            loading={loading}
          />
        </div>

        {/* News feed panel */}
        <div className="lg:col-span-5">
          <NewsFeedPanel
            stale={data?.news?.stale ?? false}
            data={data?.news?.data ?? null}
            loading={loading}
          />
        </div>
      </div>
    </div>
  );
}
