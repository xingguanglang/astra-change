using System;
using System.Collections.Generic;

namespace Astra.Rewards
{
    /// <summary>单机内存奖励服务。所有玩家请求共享同一个服务实例。</summary>
    public sealed class RewardService
    {
        private readonly object gate = new object();
        private readonly SortedDictionary<int, Reward> rewards = new SortedDictionary<int, Reward>();
        private readonly Dictionary<int, Inventory> inventories = new Dictionary<int, Inventory>();
        private readonly HashSet<int> claimed = new HashSet<int>();

        public RewardService(int capacityPerPlayer, params Reward[] grants)
        {
            if (capacityPerPlayer < 0) throw new ArgumentOutOfRangeException("capacityPerPlayer");
            if (grants == null) throw new ArgumentNullException("grants");
            foreach (Reward reward in grants)
            {
                rewards.Add(reward.Id, reward);
                if (!inventories.ContainsKey(reward.OwnerId))
                    inventories.Add(reward.OwnerId, new Inventory(capacityPerPlayer));
            }
        }

        /// <summary>按编号领取单份奖励，保留原有单领接口和错误状态。</summary>
        public ClaimResult Claim(int actorId, int rewardId)
        {
            lock (gate)
            {
                Reward reward;
                if (!rewards.TryGetValue(rewardId, out reward))
                    return new ClaimResult(rewardId, ClaimStatus.NotFound);
                return ClaimLocked(actorId, reward);
            }
        }

        /// <summary>一键领取本人全部奖励，按编号升序处理。某份放不下时继续尝试后面的奖励。</summary>
        public ClaimResult[] ClaimAll(int actorId)
        {
            lock (gate)
            {
                var results = new List<ClaimResult>();
                foreach (Reward reward in rewards.Values)
                {
                    if (reward.OwnerId == actorId)
                        results.Add(ClaimLocked(actorId, reward));
                }
                return results.ToArray();
            }
        }

        /// <summary>单领和批量领取共用的发奖逻辑。锁内先校验归属和幂等性，入包成功才标记已领取。</summary>
        private ClaimResult ClaimLocked(int actorId, Reward reward)
        {
            if (reward.OwnerId != actorId)
                return new ClaimResult(reward.Id, ClaimStatus.Forbidden);
            if (claimed.Contains(reward.Id))
                return new ClaimResult(reward.Id, ClaimStatus.AlreadyClaimed);

            Inventory inventory = inventories[actorId];
            if (!inventory.TryAdd(reward.Amount))
                return new ClaimResult(reward.Id, ClaimStatus.InventoryFull);

            claimed.Add(reward.Id);
            return new ClaimResult(reward.Id, ClaimStatus.Claimed);
        }

        /// <summary>读取一致的背包数量，便于测试核对是否重复发奖。</summary>
        internal int InventoryCount(int actorId)
        {
            lock (gate)
            {
                Inventory inventory;
                return inventories.TryGetValue(actorId, out inventory) ? inventory.Count : 0;
            }
        }
    }
}
