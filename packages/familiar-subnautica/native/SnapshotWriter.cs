using System;
using System.Globalization;
using System.IO;
using System.Text;
using UnityEngine;

namespace Familiar.Subnautica
{
    /// <summary>Builds the pipe-delimited snapshot and replaces telemetry.txt atomically.</summary>
    public sealed class SnapshotWriter
    {
        public const int FormatVersion = 1;

        private readonly string _dir;
        private readonly EventRing _ring;
        private readonly string _sessionId = Guid.NewGuid().ToString("N").Substring(0, 8);
        private readonly string _tmpPath;
        private bool _loggedFirstWrite;
        private float _nextIoWarnTime;

        public string TelemetryPath { get; private set; }

        public SnapshotWriter(string dir, EventRing ring)
        {
            _dir = dir;
            _ring = ring;
            TelemetryPath = Path.Combine(dir, "telemetry.txt");
            _tmpPath = TelemetryPath + ".tmp";
        }

        private static string F(float value)
        {
            return float.IsNaN(value) || float.IsInfinity(value) ? "0" : value.ToString("0.###", CultureInfo.InvariantCulture);
        }

        private static string B(bool value)
        {
            return value ? "1" : "0";
        }

        private static string S(string value)
        {
            return EventRing.Sanitize(value);
        }

        public void Write()
        {
            try
            {
                var text = Build();
                if (text == null)
                    return;
                Directory.CreateDirectory(_dir);
                using (var stream = new FileStream(_tmpPath, FileMode.Create, FileAccess.Write, FileShare.ReadWrite))
                {
                    var bytes = new UTF8Encoding(false).GetBytes(text);
                    stream.Write(bytes, 0, bytes.Length);
                }
                if (File.Exists(TelemetryPath))
                    File.Replace(_tmpPath, TelemetryPath, null);
                else
                    File.Move(_tmpPath, TelemetryPath);
                if (!_loggedFirstWrite)
                {
                    _loggedFirstWrite = true;
                    Plugin.Log.LogInfo("First telemetry snapshot written.");
                }
            }
            catch (IOException e)
            {
                WarnIo(e);
            }
            catch (UnauthorizedAccessException e)
            {
                WarnIo(e);
            }
            catch (Exception e)
            {
                Plugin.Log.LogWarning("snapshot failed: " + e.Message);
            }
        }

        private void WarnIo(Exception e)
        {
            var now = Time.realtimeSinceStartup;
            if (now < _nextIoWarnTime)
                return;
            _nextIoWarnTime = now + 30f;
            Plugin.Log.LogWarning("snapshot I/O retry: " + e.Message);
        }

        /// <summary>Returns null when no save is loaded (Player.main is absent), so the last snapshot goes stale.</summary>
        private string Build()
        {
            var player = Player.main;
            if (player == null)
                return null;
            var sb = new StringBuilder(1024);
            sb.Append("FORMAT|").Append(FormatVersion).Append('\n');
            sb.Append("SESSION|").Append(_sessionId).Append('|').Append(EventRing.UtcNow()).Append('|').Append(S(GameMode())).Append('\n');
            AppendPlayer(sb, player);
            var pos = player.transform.position;
            sb.Append("POS|").Append(F(pos.x)).Append('|').Append(F(pos.y)).Append('|').Append(F(pos.z)).Append('\n');
            AppendEquipment(sb);
            AppendVehicle(sb, player);
            AppendCyclops(sb, player);
            AppendBase(sb, player);
            AppendQuiet(sb, player);
            foreach (var e in _ring.Snapshot())
                sb.Append(EventRing.Format(e)).Append('\n');
            sb.Append("END\n");
            return sb.ToString();
        }

        private static string GameMode()
        {
            var mode = Private.Get(null, typeof(GameModeUtils), "currentGameMode");
            var name = mode != null ? mode.ToString() : "unknown";
            return name == "None" ? "Survival" : name;
        }

        private static void AppendPlayer(StringBuilder sb, Player player)
        {
            var live = player.GetComponent<LiveMixin>();
            var survival = player.GetComponent<Survival>();
            var oxygen = player.oxygenMgr;
            var dayNight = DayNightCycle.main;
            sb.Append("PLAYER|")
                .Append(F(live != null ? live.health : 0)).Append('|')
                .Append(F(live != null ? live.maxHealth : 0)).Append('|')
                .Append(F(oxygen != null ? oxygen.GetOxygenAvailable() : 0)).Append('|')
                .Append(F(oxygen != null ? oxygen.GetOxygenCapacity() : 0)).Append('|')
                .Append(F(survival != null ? survival.food : 0)).Append('|')
                .Append(F(survival != null ? survival.water : 0)).Append('|')
                .Append(F(Ocean.GetDepthOf(player.gameObject))).Append('|')
                .Append(S(player.GetBiomeString())).Append('|')
                .Append(B(player.IsUnderwater())).Append('|')
                .Append(player.motorMode).Append('|')
                .Append(F(0)).Append('|')   // radiation: no stable read-only accessor verified yet
                .Append(B(false)).Append('|') // infected: same
                .Append(F(WaterTemperature(player.transform.position))).Append('|')
                .Append(dayNight != null ? ((int)dayNight.GetDay()).ToString(CultureInfo.InvariantCulture) : "0").Append('|')
                .Append(F(dayNight != null ? (float)dayNight.GetDayScalar() : 0))
                .Append('\n');
        }

        private static float WaterTemperature(Vector3 position)
        {
            var sim = WaterTemperatureSimulation.main;
            return sim != null ? sim.GetTemperature(position) : 0f;
        }

        private static void AppendEquipment(StringBuilder sb)
        {
            var equipment = Inventory.main != null ? Inventory.main.equipment : null;
            sb.Append("EQUIP");
            foreach (var slot in new[] { "Foots", "Head", "Body", "Gloves", "Tank" })
            {
                var tech = equipment != null ? equipment.GetTechTypeInSlot(slot) : TechType.None;
                sb.Append('|').Append(tech);
            }
            sb.Append('\n');
        }

        private static void AppendVehicle(StringBuilder sb, Player player)
        {
            var vehicle = player.currentMountedVehicle;
            if (vehicle == null)
            {
                sb.Append("VEHICLE|none\n");
                return;
            }
            var live = vehicle.liveMixin;
            float power = 0, maxPower = 0;
            var energy = Private.Get(vehicle, typeof(Vehicle), "energyInterface") as EnergyInterface;
            if (energy != null)
                energy.GetValues(out power, out maxPower);
            var kind = vehicle is Exosuit ? "exosuit" : vehicle is SeaMoth ? "seamoth" : "vehicle";
            var depth = Ocean.GetDepthOf(vehicle.gameObject);
            var crush = vehicle.GetComponent<CrushDamage>();
            sb.Append("VEHICLE|").Append(kind).Append('|').Append(S(vehicle.GetName())).Append('|')
                .Append(F(live != null ? live.health : 0)).Append('|')
                .Append(F(live != null ? live.maxHealth : 0)).Append('|')
                .Append(F(power)).Append('|').Append(F(maxPower)).Append('|')
                .Append(F(depth)).Append('|')
                .Append(F(crush != null ? crush.crushDepth : 0)).Append('|')
                .Append(B(vehicle.docked))
                .Append('\n');
        }

        private static void AppendCyclops(StringBuilder sb, Player player)
        {
            var sub = player.currentSub;
            if (sub == null || !sub.isCyclops)
                return;
            var motor = sub.GetComponentInChildren<CyclopsMotorMode>();
            var noise = sub.GetComponentInChildren<CyclopsNoiseManager>();
            var fire = sub.GetComponentInChildren<SubFire>();
            var shield = sub.GetComponentInChildren<CyclopsShieldButton>();
            var sonar = sub.GetComponentInChildren<CyclopsSonarButton>();
            var crush = sub.GetComponent<CrushDamage>();
            if (crush == null)
                crush = sub.GetComponentInChildren<CrushDamage>();
            sb.Append("CYCLOPS|")
                .Append(motor != null ? motor.cyclopsMotorMode.ToString() : "unknown").Append('|')
                .Append(B(sub.silentRunning)).Append('|')
                .Append(F(noise != null ? noise.GetNoisePercent() : 0)).Append('|')
                .Append(fire != null ? fire.GetFireCount() : 0).Append('|')
                .Append(LeakCount(sub)).Append('|')
                .Append(B(sub.fireSuppressionState)).Append('|')
                .Append(B(shield != null && Private.Bool(shield, "active"))).Append('|')
                .Append(B(sonar != null && Private.Bool(sonar, "sonarActive"))).Append('|')
                .Append(B(motor != null && motor.engineOn)).Append('|')
                .Append(F(crush != null ? crush.crushDepth : 0))
                .Append('\n');
        }

        private static int LeakCount(SubRoot sub)
        {
            var manager = sub.GetComponentInChildren<CyclopsExternalDamageManager>();
            if (manager == null || manager.damagePoints == null)
                return 0;
            var leaks = 0;
            foreach (var point in manager.damagePoints)
                if (point != null && point.gameObject.activeSelf)
                    leaks++;
            return leaks;
        }

        private static void AppendBase(StringBuilder sb, Player player)
        {
            var sub = player.currentSub;
            if (sub == null)
            {
                sb.Append("BASE|0|0|0|0|0|0|0\n");
                return;
            }
            float power = 0, maxPower = 0;
            if (sub.powerRelay != null)
            {
                power = sub.powerRelay.GetPower();
                maxPower = sub.powerRelay.GetMaxPower();
            }
            var live = sub.GetComponent<LiveMixin>();
            var hull = live != null && live.maxHealth > 0 ? live.health / live.maxHealth : 1f;
            sb.Append("BASE|1|").Append(B(sub.isCyclops)).Append('|').Append(B(sub.isBase)).Append('|')
                .Append(F(power)).Append('|').Append(F(maxPower)).Append('|')
                .Append(F(hull)).Append('|').Append(B(hull < 1f)).Append('\n');
        }

        private static void AppendQuiet(StringBuilder sb, Player player)
        {
            var menu = IngameMenu.main;
            var pda = player.GetPDA();
            sb.Append("QUIET|")
                .Append(B(menu != null && menu.gameObject.activeInHierarchy)).Append('|')
                .Append(B(pda != null && pda.isOpen)).Append('|')
                .Append(B(Subtitles.HasQueued())).Append('|')
                .Append(B(Plugin.VoicePlaying()))
                .Append('\n');
        }
    }
}
