using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace Familiar.Subnautica
{
    /// <summary>One recorded hook event. Fields are already sanitized.</summary>
    public sealed class GameEvent
    {
        public long Seq;
        public string Timestamp;
        public string Kind;
        public string[] Fields;
    }

    /// <summary>Bounded, thread-safe ring of the most recent hook events with a monotonic sequence.</summary>
    public sealed class EventRing
    {
        public const int Capacity = 64;

        private readonly object _lock = new object();
        private readonly Queue<GameEvent> _events = new Queue<GameEvent>(Capacity);
        private long _seq;

        public static string Sanitize(string value)
        {
            if (string.IsNullOrEmpty(value))
                return "";
            return value.Replace('|', '/').Replace('\r', ' ').Replace('\n', ' ');
        }

        public static string UtcNow()
        {
            return DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture);
        }

        public void Add(string kind, params string[] fields)
        {
            var clean = new string[fields.Length];
            for (var i = 0; i < fields.Length; i++)
                clean[i] = Sanitize(fields[i]);
            lock (_lock)
            {
                _seq++;
                _events.Enqueue(new GameEvent { Seq = _seq, Timestamp = UtcNow(), Kind = kind, Fields = clean });
                while (_events.Count > Capacity)
                    _events.Dequeue();
            }
        }

        /// <summary>Oldest to newest.</summary>
        public GameEvent[] Snapshot()
        {
            lock (_lock)
                return _events.ToArray();
        }

        public static string Format(GameEvent e)
        {
            var sb = new StringBuilder("EVENT|");
            sb.Append(e.Seq.ToString(CultureInfo.InvariantCulture)).Append('|').Append(e.Timestamp).Append('|').Append(e.Kind);
            foreach (var field in e.Fields)
                sb.Append('|').Append(field);
            return sb.ToString();
        }
    }
}
