using System;

namespace Astra.Rewards
{
    /// <summary>单个玩家的背包。由奖励服务在同一把锁内读写。</summary>
    internal sealed class Inventory
    {
        private readonly int capacity;

        public Inventory(int capacity)
        {
            if (capacity < 0) throw new ArgumentOutOfRangeException("capacity");
            this.capacity = capacity;
        }

        public int Count { get; private set; }

        /// <summary>整份奖励一次入包。容量不足时返回 false，背包数量不变。</summary>
        public bool TryAdd(int amount)
        {
            if (amount <= 0) throw new ArgumentOutOfRangeException("amount");
            if (amount > capacity - Count) return false;
            Count += amount;
            return true;
        }
    }
}
