using System;

namespace Astra.Rewards
{
    /// <summary>奖励编号在服务内唯一，归属玩家和发放数量在创建后固定。</summary>
    public sealed class Reward
    {
        public readonly int Id;
        public readonly int OwnerId;
        public readonly int Amount;

        public Reward(int id, int ownerId, int amount)
        {
            if (id <= 0) throw new ArgumentOutOfRangeException("id");
            if (ownerId <= 0) throw new ArgumentOutOfRangeException("ownerId");
            if (amount <= 0) throw new ArgumentOutOfRangeException("amount");
            Id = id;
            OwnerId = ownerId;
            Amount = amount;
        }
    }

    public enum ClaimStatus
    {
        Claimed,
        AlreadyClaimed,
        InventoryFull,
        Forbidden,
        NotFound
    }

    /// <summary>单领和一键领取共用每份奖励的领取结果。</summary>
    public sealed class ClaimResult
    {
        public readonly int RewardId;
        public readonly ClaimStatus Status;

        public ClaimResult(int rewardId, ClaimStatus status)
        {
            RewardId = rewardId;
            Status = status;
        }
    }
}
