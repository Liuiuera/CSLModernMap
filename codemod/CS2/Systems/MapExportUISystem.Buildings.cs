using System;
using System.Collections.Generic;
using System.Text;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    /// <summary>采集建筑及其用途数据</summary>
    public sealed partial class MapExportUISystem
    {
        private (int Count, AreaExportResult Areas) AppendBuildings(StringBuilder json, StringBuilder areaJson, CmmIssueCollector issues,
            Dictionary<int, int> networkGrowth, HashSet<Entity> exportedNetworks,
            Dictionary<Entity, (string Custom, string Game)> roadNames)
        {
            var nameSystem = World.GetOrCreateSystemManaged<Game.UI.NameSystem>();
            var labels = Game.SceneFlow.GameManager.instance.localizationManager.activeDictionary;
            if (!labels.TryGetValue("Assets.ADDRESS_NAME_FORMAT", out var addressFormat))
                issues.Warn("ADDRESS_FORMAT_MISSING", "Missing Assets.ADDRESS_NAME_FORMAT; street addresses omitted.");
            var candidates = CollectBuildingEntities(out var structuralParents);
            var entities = new List<Entity>(candidates.Count);
            var prefabs = new Dictionary<Entity, BuildingPrefab>();
            var included = new Dictionary<int, BuildingPrefab>();
            foreach (var entity in candidates.Values)
            {
                if (EntityManager.HasComponent<Game.Buildings.TrafficSpawner>(entity)) continue;
                var prefab = GetPrefabEntity(entity);
                if (!prefabs.TryGetValue(prefab, out var info))
                    prefabs[prefab] = info = ReadBuildingPrefab(prefab);
                if (math.any(info.Lot <= 0f)) continue;
                included.Add(entity.Index, info);
                entities.Add(entity);
            }

            var childrenByParent = new Dictionary<int, List<int>>();
            var parentByChild = new Dictionary<int, int>();
            foreach (var pair in structuralParents)
                if (included.ContainsKey(pair.Key) && included.ContainsKey(pair.Value))
                    AddChildLink(childrenByParent, parentByChild, pair.Value, pair.Key);
            foreach (var entity in entities)
            {
                if (EntityManager.HasComponent<Game.Common.Owner>(entity))
                {
                    var parent = EntityManager.GetComponentData<Game.Common.Owner>(entity).m_Owner;
                    if (included.ContainsKey(parent.Index))
                        AddChildLink(childrenByParent, parentByChild, parent.Index, entity.Index);
                }
                if (EntityManager.HasComponent<Game.Buildings.InstalledUpgrade>(entity))
                {
                    var upgrades = EntityManager.GetBuffer<Game.Buildings.InstalledUpgrade>(entity, true);
                    for (var u = 0; u < upgrades.Length; u++)
                    {
                        var child = upgrades[u].m_Upgrade;
                        if (included.ContainsKey(child.Index))
                            AddChildLink(childrenByParent, parentByChild, entity.Index, child.Index);
                    }
                }
                if (EntityManager.HasComponent<Game.Objects.Attached>(entity))
                {
                    var parent = EntityManager.GetComponentData<Game.Objects.Attached>(entity).m_Parent;
                    if (included.ContainsKey(parent.Index))
                        AddChildLink(childrenByParent, parentByChild, parent.Index, entity.Index);
                }
            }

            var structures = CollectBuildingStructures(
                entities, included, childrenByParent, parentByChild, issues);
            var buildingGrowth = ReadGrowthLayer("Building", issues, () =>
                ReadBuildingGrowth(entities, parentByChild, childrenByParent, networkGrowth, exportedNetworks, issues));
            foreach (var children in childrenByParent.Values)
            {
                children.Sort();
            }

            var visited = new HashSet<int>();
            int RootBuilding(int id)
            {
                visited.Clear();
                while (parentByChild.TryGetValue(id, out var parent) && visited.Add(id)) id = parent;
                return id;
            }

            var written = 0;
            foreach (var entity in entities)
            {
                var transform = EntityManager.GetComponentData<Game.Objects.Transform>(entity);
                var info = included[entity.Index];
                var prefabName = info.Name;
                bool hasCustomName;
                var displayName = GetRenderedDisplayName(
                    nameSystem, entity, "buildings", out hasCustomName);
                var category = info.Category;

                var hasParent = parentByChild.TryGetValue(entity.Index, out var parentId);
                var classification = ClassifyBuilding(entity, info);
                if (hasParent && classification.Role == "OTHER")
                {
                    var root = RootBuilding(parentId);
                    classification = ClassifyBuilding(candidates[root], included[root]);
                }

                List<int> childIds;
                var hasChildren = childrenByParent.TryGetValue(entity.Index, out childIds);

                if (written > 0)
                {
                    json.AppendLine(",");
                }

                json.Append("    {\"id\": ").Append(entity.Index);
                json.Append(", \"name\": ");
                CmmJson.AppendString(json, prefabName);
                json.Append(", \"display_name\": {\"text\": ");
                CmmJson.AppendString(json, displayName);
                json.Append(", \"source\": ");
                CmmJson.AppendString(json, string.IsNullOrEmpty(displayName)
                    ? "empty"
                    : (hasCustomName ? "custom" : "game"));
                json.Append('}');
                AppendBuildingCategory(json, category);
                AppendBuildingPlace(json, entity, classification.Role, nameSystem, roadNames, addressFormat);
                AppendObjectHeight(json, info, transform);
                var zoned = info.Zone;
                CmmJson.AppendProperty(json, "growth_kind", zoned.Role != null ? "zoned" : "placed");
                CmmJson.AppendProperty(json, "growth_use", zoned.Role != null ? zoned.Role.ToLowerInvariant() : "");
                json.Append(", \"role\": ");
                CmmJson.AppendString(json, classification.Role);
                json.Append(", \"footprint\": ");
                AppendBuildingFootprint(json, transform, info.Lot);
                var hasParts = structures.TryGetValue(entity.Index, out var parts);
                CmmJson.AppendProperty(json, "geometry_source",
                    hasParts ? "cs2:structure-container" : "cs2:lot-fallback");

                json.Append(", \"parent_id\": ");
                CmmJson.AppendOptionalInt(json, hasParent, parentId);
                json.Append(", \"child_ids\": [");
                if (hasChildren) json.Append(string.Join(",", childIds));
                json.Append(']');
                json.Append(", \"station_id\": null");
                CmmJson.AppendGrowth(json, buildingGrowth, entity.Index);
                json.Append(", \"source_raw\": ");
                CmmJson.AppendString(json, prefabName);
                json.Append(", \"service\": ");
                CmmJson.AppendString(json, classification.Service);
                json.Append(", \"sub_service\": ");
                CmmJson.AppendString(json, classification.SubService);
                json.Append(", \"icls\": ");
                CmmJson.AppendString(json, prefabName);

                json.Append(", \"sub_building_id\": ");
                CmmJson.AppendOptionalInt(json, hasChildren, hasChildren ? childIds[0] : 0);
                json.Append(", \"parent_building_id\": ");
                CmmJson.AppendOptionalInt(json, hasParent, parentId);
                json.Append('}');
                written++;
                if (hasParts)
                {
                    foreach (var part in parts)
                    {
                        json.AppendLine(",");
                        AppendBuildingStructure(json, part, entity.Index, prefabName, classification, category, buildingGrowth);
                        written++;
                    }
                }
            }

            var areas = AppendAreas(areaJson, candidates, included, RootBuilding, childrenByParent, nameSystem);
            return (written, areas);
        }

        private void AppendBuildingPlace(StringBuilder json, Entity entity, string role, Game.UI.NameSystem names,
            Dictionary<Entity, (string Custom, string Game)> roadNames, string addressFormat)
        {
            if (EntityManager.HasComponent<Game.Areas.CurrentDistrict>(entity))
            {
                var district = EntityManager.GetComponentData<Game.Areas.CurrentDistrict>(entity).m_District;
                if (district != Entity.Null) json.Append(", \"district_id\": ").Append(AreaId(district));
            }

            // GetAddress 返回整条道路的 Aggregate，与道路名称缓存使用同一实体。
            if (!string.IsNullOrEmpty(addressFormat)
                && Game.Buildings.BuildingUtils.GetAddress(EntityManager, entity, out var road, out var number))
            {
                var street = roadNames.TryGetValue(road, out var pair)
                    ? (pair.Custom.Length > 0 ? pair.Custom : pair.Game)
                    : GetRenderedDisplayName(names, road, "networks", out _);
                if (street.Length > 0)
                    CmmJson.AppendProperty(json, "address", addressFormat.Replace("{NUMBER}", number.ToString())
                        .Replace("{ROAD}", street));
            }

            // 沿用游戏的租户顺序，住宅不使用底商名称。
            if (role != "COMMERCIAL" && role != "INDUSTRIAL" && role != "OFFICE") return;
            if (!EntityManager.HasBuffer<Game.Buildings.Renter>(entity)) return;
            var renters = EntityManager.GetBuffer<Game.Buildings.Renter>(entity, true);
            for (int i = 0; i < renters.Length; i++)
            {
                var renter = renters[i].m_Renter;
                if (!EntityManager.HasComponent<Game.Companies.CompanyData>(renter)) continue;
                var brand = EntityManager.GetComponentData<Game.Companies.CompanyData>(renter).m_Brand;
                var label = GetRenderedDisplayName(names, brand, "brands", out _);
                if (label.Length == 0 || label.StartsWith("Assets.NAME[", StringComparison.Ordinal)) continue;
                CmmJson.AppendProperty(json, "brand_name", label);
                break;
            }
        }

        private static void AppendBuildingFootprint(
            StringBuilder json,
            Game.Objects.Transform transform,
            float2 lotMeters)
        {
            var halfX = lotMeters.x * 0.5f;
            var halfZ = lotMeters.y * 0.5f;

            json.Append("{\"points\": [");
            AppendBuildingCorner(json, transform, -halfX, -halfZ, 0);
            AppendBuildingCorner(json, transform, halfX, -halfZ, 1);
            AppendBuildingCorner(json, transform, halfX, halfZ, 2);
            AppendBuildingCorner(json, transform, -halfX, halfZ, 3);
            json.Append("]}");
        }

        private static void AppendBuildingCorner(
            StringBuilder json,
            Game.Objects.Transform transform,
            float offsetX,
            float offsetZ,
            int index)
        {
            if (index > 0)
            {
                json.Append(", ");
            }

            var world = transform.m_Position + math.rotate(transform.m_Rotation, new float3(offsetX, 0f, offsetZ));
            json.Append("{\"x\": ").Append(CmmJson.FormatFloat(world.x))
                .Append(", \"z\": ").Append(CmmJson.FormatFloat(world.z)).Append('}');
        }

        private (string Role, string Service, string SubService) ClassifyBuilding(
            Entity entity, BuildingPrefab info)
        {
            if (info.Zone.Role != null) return info.Zone;
            var tokens = info.NameTokens;

            if (EntityManager.HasComponent<Game.Buildings.TransportStation>(entity)
                || EntityManager.HasComponent<Game.Buildings.CargoTransportStation>(entity)
                || EntityManager.HasComponent<Game.Buildings.TransportDepot>(entity))
            {
                return ("TRANSIT_STATION", "PublicTransport", TransportSubService(tokens));
            }

            if (EntityManager.HasComponent<Game.Buildings.Hospital>(entity)
                || EntityManager.HasComponent<Game.Buildings.DeathcareFacility>(entity)
                || EntityManager.HasComponent<Game.Buildings.WelfareOffice>(entity))
            {
                return ("HEALTHCARE", "HealthCare", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.School>(entity)
                || EntityManager.HasComponent<Game.Buildings.ResearchFacility>(entity))
            {
                return ("EDUCATION", "Education", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.FireStation>(entity)
                || EntityManager.HasComponent<Game.Buildings.FirewatchTower>(entity)
                || EntityManager.HasComponent<Game.Buildings.DisasterFacility>(entity)
                || EntityManager.HasComponent<Game.Buildings.EmergencyShelter>(entity))
            {
                return ("EMERGENCY", "FireDepartment", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.PoliceStation>(entity)
                || EntityManager.HasComponent<Game.Buildings.Prison>(entity))
            {
                return ("EMERGENCY", "PoliceDepartment", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.Park>(entity)
                || EntityManager.HasComponent<Game.Buildings.ParkMaintenance>(entity))
            {
                return ("PARK_SERVICE", "Beautification", "BeautificationParks");
            }

            if (EntityManager.HasComponent<Game.Buildings.LeisureProvider>(entity))
            {
                return ("LEISURE", "Beautification", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.Transformer>(entity)
                || EntityManager.HasComponent<Game.Buildings.ElectricityProducer>(entity)
                || EntityManager.HasComponent<Game.Buildings.Battery>(entity))
            {
                return ("INFRASTRUCTURE", "Electricity", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.WaterPumpingStation>(entity)
                || EntityManager.HasComponent<Game.Buildings.WaterTower>(entity)
                || EntityManager.HasComponent<Game.Buildings.WastewaterTreatmentPlant>(entity)
                || EntityManager.HasComponent<Game.Buildings.SewageOutlet>(entity))
            {
                return ("INFRASTRUCTURE", "Water", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.GarbageFacility>(entity))
            {
                return ("INFRASTRUCTURE", "Garbage", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.PostFacility>(entity)
                || EntityManager.HasComponent<Game.Buildings.TelecomFacility>(entity)
                || EntityManager.HasComponent<Game.Buildings.MaintenanceDepot>(entity)
                || EntityManager.HasComponent<Game.Buildings.AdminBuilding>(entity)
                || EntityManager.HasComponent<Game.Buildings.CarParkingFacility>(entity)
                || EntityManager.HasComponent<Game.Buildings.BicycleParkingFacility>(entity))
            {
                return ("INFRASTRUCTURE", "None", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.ResidentialProperty>(entity))
            {
                return ("RESIDENTIAL", "Residential", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.CommercialProperty>(entity))
            {
                return ("COMMERCIAL", "Commercial", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.OfficeProperty>(entity))
            {
                return ("OFFICE", "Office", "");
            }

            if (EntityManager.HasComponent<Game.Buildings.ExtractorProperty>(entity)
                || EntityManager.HasComponent<Game.Buildings.ExtractorFacility>(entity)
                || IsIndustryAreaPlaceholder(tokens))
            {
                var extract = ExtractClassification(tokens);
                return ("INDUSTRIAL", extract.Service, extract.Sub);
            }

            if (EntityManager.HasComponent<Game.Buildings.IndustrialProperty>(entity)
                || EntityManager.HasComponent<Game.Buildings.StorageProperty>(entity))
            {
                return ("INDUSTRIAL", "Industrial", "");
            }

            return ("OTHER", "None", "");
        }

        private static readonly (string Term, string Sub)[] TransportSubServiceTerms =
        {
            ("metro", "PublicTransportMetro"),
            ("subway", "PublicTransportMetro"),
            ("monorail", "PublicTransportMonorail"),
            ("tram", "PublicTransportTram"),
            ("trolley", "PublicTransportTrolleybus"),
            ("cable", "PublicTransportCableCar"),
            ("train", "PublicTransportTrain"),
            ("rail", "PublicTransportTrain"),
            ("bus", "PublicTransportBus"),
            ("taxi", "PublicTransportTaxi"),
            ("harbor", "PublicTransportShip"),
            ("harbour", "PublicTransportShip"),
            ("ship", "PublicTransportShip"),
            ("ferry", "PublicTransportShip"),
            ("airport", "PublicTransportPlane"),
            ("plane", "PublicTransportPlane"),
            ("post", "PublicTransportPost"),
            ("mail", "PublicTransportPost"),
        };

        private static (string Role, string Service, string SubService) ClassifyByZone(Game.Prefabs.ZoneData zone)
        {
            switch (zone.m_AreaType)
            {
                case Game.Zones.AreaType.Residential:
                    return ("RESIDENTIAL", "Residential", "");
                case Game.Zones.AreaType.Commercial:
                    return ("COMMERCIAL", "Commercial", "");
                case Game.Zones.AreaType.Industrial:
                    return zone.m_ZoneFlags.HasFlag(Game.Prefabs.ZoneFlags.Office)
                        ? ("OFFICE", "Office", "")
                        : ("INDUSTRIAL", "Industrial", "");
                default:
                    return (null, "", "");
            }
        }

        private (string Id, string Name, string Locale) ReadBuildingCategory(Entity category)
        {
            var name = GetPrefabName(category);
            if (name.Length == 0) return ("", "", "");
            var manager = Game.SceneFlow.GameManager.instance.localizationManager;
            var id = "Assets.NAME[" + name + "]";
            manager.activeDictionary.TryGetValue(id, out var translated);
            return (id, translated ?? "", manager.activeLocaleId ?? "");
        }

        private static void AppendBuildingCategory(StringBuilder json,
            (string Id, string Name, string Locale) category)
        {
            CmmJson.AppendProperty(json, "category_id", category.Id);
            CmmJson.AppendProperty(json, "category_name", category.Name);
            CmmJson.AppendProperty(json, "category_locale", category.Locale);
        }

        private static string TransportSubService(List<string> tokens)
        {
            foreach (var (term, sub) in TransportSubServiceTerms)
            {
                if (HasToken(tokens, term))
                {
                    return sub;
                }
            }

            return "";
        }

        private static (string Service, string Sub) ExtractClassification(List<string> tokens)
        {
            foreach (var token in tokens)
            {
                if (StartsWith(token, "fish") || StartsWith(token, "aquacultur"))
                {
                    return ("Fishing", "");
                }

                if (StartsWith(token, "farm") || StartsWith(token, "agricultur")
                    || StartsWith(token, "greenhouse") || StartsWith(token, "livestock")
                    || StartsWith(token, "crop") || StartsWith(token, "grain")
                    || StartsWith(token, "vegetable") || StartsWith(token, "cotton"))
                {
                    return ("PlayerIndustry", "PlayerIndustryFarming");
                }

                if (StartsWith(token, "forest") || StartsWith(token, "timber")
                    || StartsWith(token, "logging"))
                {
                    return ("PlayerIndustry", "PlayerIndustryForestry");
                }

                if (StartsWith(token, "ore") || StartsWith(token, "mine") || StartsWith(token, "mining")
                    || StartsWith(token, "coal") || StartsWith(token, "stone"))
                {
                    return ("PlayerIndustry", "PlayerIndustryOre");
                }

                if (StartsWith(token, "oil") || StartsWith(token, "petrol")
                    || StartsWith(token, "drill") || StartsWith(token, "pump"))
                {
                    return ("PlayerIndustry", "PlayerIndustryOil");
                }
            }

            return ("PlayerIndustry", "");
        }

        private static bool IsIndustryAreaPlaceholder(List<string> tokens)
        {
            return HasToken(tokens, "placeholder") && HasToken(tokens, "area");
        }

        private static List<string> Tokens(string name)
        {
            var tokens = new List<string>();
            int start = 0;
            for (int i = 0; i < name.Length; i++)
            {
                bool separator = !char.IsLetterOrDigit(name[i]);
                if (!separator && !char.IsUpper(name[i])) continue;
                if (start < i) tokens.Add(name.Substring(start, i - start).ToLowerInvariant());
                start = separator ? i + 1 : i;
            }
            if (start < name.Length) tokens.Add(name.Substring(start).ToLowerInvariant());
            return tokens;
        }

        private static bool StartsWith(string token, string term)
        {
            return token.StartsWith(term, StringComparison.Ordinal);
        }

        private static bool HasToken(List<string> tokens, string term)
        {
            foreach (var token in tokens)
            {
                if (StartsWith(token, term))
                {
                    return true;
                }
            }

            return false;
        }
    }
}
