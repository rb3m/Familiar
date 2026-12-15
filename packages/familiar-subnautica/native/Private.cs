using HarmonyLib;

namespace Familiar.Subnautica
{
    /// <summary>
    /// Reads a field or property that the shipped (un-publicized) game assembly keeps non-public.
    /// Reflection by name keeps the plugin independent of which game build it is compiled against.
    /// </summary>
    public static class Private
    {
        /// <summary>Value of a (possibly static) field or property, or null when the member is absent.</summary>
        public static object Get(object target, System.Type type, string name)
        {
            var field = AccessTools.Field(type, name);
            if (field != null)
                return field.GetValue(target);
            var property = AccessTools.Property(type, name);
            return property != null ? property.GetValue(target, null) : null;
        }

        public static bool Bool(object target, string name)
        {
            if (target == null)
                return false;
            return Get(target, target.GetType(), name) is bool value && value;
        }
    }
}
