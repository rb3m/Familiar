using BepInEx;
using BepInEx.Logging;
using HarmonyLib;
using UnityEngine;

namespace Familiar.Subnautica
{
    /// <summary>Read-only telemetry plugin: snapshots game state every 0.5 s and records hook events.</summary>
    [BepInPlugin(PluginGuid, "Familiar Telemetry", "0.1.0")]
    public sealed class Plugin : BaseUnityPlugin
    {
        public const string PluginGuid = "app.familiar.subnautica.telemetry";
        private const float IntervalSeconds = 0.5f;
        private const float VoiceWindowSeconds = 3f;

        internal static ManualLogSource Log;
        private static float _lastVoiceTime = float.NegativeInfinity;

        private EventRing _ring;
        private SnapshotWriter _writer;
        private float _nextTick;

        /// <summary>Called by the VoiceNotificationManager hook (game thread).</summary>
        internal static void NoteVoice()
        {
            _lastVoiceTime = Time.realtimeSinceStartup;
        }

        internal static bool VoicePlaying()
        {
            return Time.realtimeSinceStartup - _lastVoiceTime < VoiceWindowSeconds;
        }

        private void Awake()
        {
            Log = Logger;
            _ring = new EventRing();
            _writer = new SnapshotWriter(System.IO.Path.Combine(Paths.PluginPath, "Familiar"), _ring);
            Hooks.Install(new Harmony(PluginGuid), _ring);
            Log.LogInfo("Familiar telemetry writing to " + _writer.TelemetryPath);
        }

        private void Update()
        {
            var now = Time.realtimeSinceStartup;
            if (now < _nextTick)
                return;
            _nextTick = now + IntervalSeconds;
            Hooks.FlushDamage();
            _writer.Write();
        }
    }
}
