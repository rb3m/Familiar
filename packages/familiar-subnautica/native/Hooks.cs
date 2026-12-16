using System;
using System.Collections.Generic;
using System.Globalization;
using HarmonyLib;
using UnityEngine;

namespace Familiar.Subnautica
{
    /// <summary>Harmony hooks that record instantaneous game events. All hooks are read-only Postfixes.</summary>
    public static class Hooks
    {
        private static EventRing _ring;
        private static readonly object DamageLock = new object();
        private static readonly Dictionary<string, PendingDamage> Pending = new Dictionary<string, PendingDamage>();

        private sealed class PendingDamage
        {
            public string Target, Dealer, Type;
            public float Total;
            public int Hits;
        }

        public static string F(float value)
        {
            return value.ToString("0.##", CultureInfo.InvariantCulture);
        }

        public static void Install(Harmony harmony, EventRing ring)
        {
            _ring = ring;
            harmony.PatchAll(typeof(Hooks).Assembly);
        }

        /// <summary>Move coalesced damage into the ring; called by the plugin on each 0.5 s flush.</summary>
        public static void FlushDamage()
        {
            PendingDamage[] batch;
            lock (DamageLock)
            {
                if (Pending.Count == 0)
                    return;
                batch = new PendingDamage[Pending.Count];
                Pending.Values.CopyTo(batch, 0);
                Pending.Clear();
            }
            foreach (var d in batch)
                _ring.Add("damage", d.Target, d.Dealer, d.Type, F(d.Total), d.Hits.ToString(CultureInfo.InvariantCulture));
        }

        internal static void Safe(Action action)
        {
            try { action(); }
            catch (Exception e) { Plugin.Log.LogWarning("hook failed: " + e.Message); }
        }

        private static string TargetOf(LiveMixin mixin)
        {
            var player = Player.main;
            if (player == null || mixin == null)
                return null;
            if (mixin.gameObject == player.gameObject)
                return "player";
            var vehicle = player.currentMountedVehicle;
            if (vehicle != null && mixin.GetComponentInParent<Vehicle>() == vehicle)
                return vehicle is Exosuit ? "exosuit" : vehicle is SeaMoth ? "seamoth" : "vehicle";
            var sub = player.currentSub;
            if (sub != null && mixin.GetComponentInParent<SubRoot>() == sub)
                return sub.isCyclops ? "cyclops" : "base";
            return null;
        }

        private static string DealerOf(GameObject dealer)
        {
            if (dealer == null)
                return "none";
            var tag = dealer.GetComponentInParent<TechTag>();
            if (tag != null)
                return tag.type.ToString();
            var tech = CraftData.GetTechType(dealer);
            return tech != TechType.None ? tech.ToString() : dealer.name;
        }

        [HarmonyPatch(typeof(Player), nameof(Player.Update))]
        private static class PlayerUpdatePatch
        {
            private static void Postfix()
            {
                Safe(Plugin.Tick);
            }
        }

        [HarmonyPatch(typeof(LiveMixin), nameof(LiveMixin.TakeDamage))]
        private static class TakeDamagePatch
        {
            private static void Postfix(LiveMixin __instance, float originalDamage, DamageType type, GameObject dealer)
            {
                Safe(() =>
                {
                    var target = TargetOf(__instance);
                    if (target == null)
                        return;
                    var dealerName = DealerOf(dealer);
                    var typeName = type.ToString();
                    var key = target + "\u0001" + dealerName + "\u0001" + typeName;
                    lock (DamageLock)
                    {
                        if (!Pending.TryGetValue(key, out var entry))
                            Pending[key] = entry = new PendingDamage { Target = target, Dealer = dealerName, Type = typeName };
                        entry.Total += originalDamage;
                        entry.Hits++;
                    }
                });
            }
        }

        // Scan() runs every frame while the scanner beam is on; only Done/Researched are events.
        // The target can be destroyed by the scan, so the Prefix remembers its TechType.
        [HarmonyPatch(typeof(PDAScanner), nameof(PDAScanner.Scan))]
        private static class ScanPatch
        {
            private static void Prefix(out TechType __state)
            {
                __state = PDAScanner.scanTarget.isValid ? PDAScanner.scanTarget.techType : TechType.None;
            }

            private static void Postfix(PDAScanner.Result __result, TechType __state)
            {
                if (__state == TechType.None || (__result != PDAScanner.Result.Done && __result != PDAScanner.Result.Researched))
                    return;
                Safe(() =>
                {
                    var data = PDAScanner.GetEntryData(__state);
                    var total = data != null && data.isFragment ? data.totalFragments : 0;
                    var unlocked = 0;
                    if (total > 0 && PDAScanner.GetPartialEntryByKey(__state, out var entry) && entry != null)
                        unlocked = entry.unlocked;
                    var complete = total == 0 || __result == PDAScanner.Result.Researched;
                    _ring.Add("scan", __state.ToString(), Language.main.Get(__state.AsString(false)),
                        unlocked.ToString(CultureInfo.InvariantCulture), total.ToString(CultureInfo.InvariantCulture),
                        complete ? "1" : "0");
                });
            }
        }

        [HarmonyPatch(typeof(PDAEncyclopedia), nameof(PDAEncyclopedia.Add), typeof(string), typeof(bool))]
        private static class EncyclopediaPatch
        {
            private static void Postfix(string key, bool verbose)
            {
                if (!verbose || string.IsNullOrEmpty(key))
                    return;
                Safe(() => _ring.Add("encyclopedia", key, Language.main.Get("Ency_" + key)));
            }
        }

        [HarmonyPatch(typeof(Survival), nameof(Survival.Eat))]
        private static class EatPatch
        {
            private static void Postfix(GameObject useObj, bool __result)
            {
                if (!__result)
                    return;
                Safe(() =>
                {
                    var tech = CraftData.GetTechType(useObj);
                    var eatable = useObj != null ? useObj.GetComponent<Eatable>() : null;
                    _ring.Add("eat", tech.ToString(), Language.main.Get(tech.AsString(false)),
                        eatable != null ? F(eatable.GetFoodValue()) : "0",
                        eatable != null ? F(eatable.GetWaterValue()) : "0",
                        eatable != null && eatable.IsRotten() ? "1" : "0");
                });
            }
        }

        [HarmonyPatch(typeof(VoiceNotificationManager), nameof(VoiceNotificationManager.PlayVoiceNotification))]
        private static class VoicePatch
        {
            private static void Postfix(VoiceNotificationManager __instance, VoiceNotification vo)
            {
                Safe(() =>
                {
                    if (vo == null)
                        return;
                    Plugin.NoteVoice();
                    var sub = Player.main != null ? Player.main.currentSub : null;
                    var category = "bridge";
                    if (sub != null && sub.isCyclops)
                    {
                        if (vo == sub.welcomeNotification) category = "cyclops_welcome";
                        else if (vo == sub.welcomeNotificationIssue) category = "cyclops_welcome_issue";
                        else if (vo == sub.welcomeNotificationEmergency) category = "cyclops_welcome_emergency";
                    }
                    _ring.Add("voice", vo.text, category);
                });
            }
        }
    }
}
