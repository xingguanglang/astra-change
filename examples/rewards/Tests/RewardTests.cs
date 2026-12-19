using System;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;

namespace Astra.Rewards
{
    [AttributeUsage(AttributeTargets.Method)]
    internal sealed class TestAttribute : Attribute { }

    internal static class RewardTests
    {
        private static void Equal<T>(T expected, T actual)
        {
            if (!object.Equals(expected, actual))
                throw new Exception(string.Format("Expected {0}, got {1}", expected, actual));
        }

        private static void ExpectDenied(Action claim)
        {
            try { claim(); }
            catch (UnauthorizedAccessException) { return; }
            throw new Exception("Unauthenticated claim was accepted.");
        }

        /// <summary>兼容旧单领。不存在的编号不发奖，重复单领不重复入包。</summary>
        [Test]
        public static void SingleClaimKeepsExistingBehavior()
        {
            var service = new RewardService(5, new Reward(10, 1, 2));
            var player = new RewardController(service, 1);
            Equal(ClaimStatus.NotFound, player.Claim(99).Status);
            Equal(ClaimStatus.Claimed, player.Claim(10).Status);
            Equal(ClaimStatus.AlreadyClaimed, player.Claim(10).Status);
            Equal(2, service.InventoryCount(1));
        }

        /// <summary>单领后再一键领取，重复批量请求仍只发一次。</summary>
        [Test]
        public static void ClaimAllIsIdempotentAfterSingleClaim()
        {
            var service = new RewardService(3, new Reward(20, 1, 1), new Reward(10, 1, 2));
            var player = new RewardController(service, 1);
            player.Claim(10);
            ClaimResult[] first = player.ClaimAll();
            Equal(2, first.Length);
            Equal(10, first[0].RewardId);
            Equal(ClaimStatus.AlreadyClaimed, first[0].Status);
            Equal(ClaimStatus.Claimed, first[1].Status);
            ClaimResult[] retry = player.ClaimAll();
            Equal(ClaimStatus.AlreadyClaimed, retry[0].Status);
            Equal(ClaimStatus.AlreadyClaimed, retry[1].Status);
            Equal(ClaimStatus.AlreadyClaimed, player.Claim(20).Status);
            Equal(3, service.InventoryCount(1));
        }

        /// <summary>未登录用户不能走单领或一键领取入口。</summary>
        [Test]
        public static void BothEndpointsRequireAuthentication()
        {
            var service = new RewardService(1, new Reward(1, 1, 1));
            var guest = new RewardController(service, 0);
            ExpectDenied(() => guest.Claim(1));
            ExpectDenied(() => guest.ClaimAll());
            Equal(0, service.InventoryCount(1));
        }

        /// <summary>越权领取被拒绝，批量结果不包含其他玩家的奖励。</summary>
        [Test]
        public static void ClaimAllOnlyReturnsOwnedRewards()
        {
            var service = new RewardService(5, new Reward(10, 1, 1), new Reward(20, 2, 5));
            var player = new RewardController(service, 1);
            Equal(ClaimStatus.Forbidden, player.Claim(20).Status);
            ClaimResult[] results = player.ClaimAll();
            Equal(1, results.Length);
            Equal(10, results[0].RewardId);
            Equal(1, service.InventoryCount(1));
            Equal(0, service.InventoryCount(2));
            Equal(ClaimStatus.Claimed, new RewardController(service, 2).Claim(20).Status);
            Equal(ClaimStatus.Forbidden, player.Claim(20).Status);
            Equal(0, new RewardController(service, 3).ClaimAll().Length);
        }

        /// <summary>容量不足的奖励不标已领。后续能放下的奖励继续发放。</summary>
        [Test]
        public static void ClaimAllSkipsOversizedRewardWithoutConsumingIt()
        {
            var service = new RewardService(3,
                new Reward(30, 1, 1), new Reward(20, 1, 2), new Reward(10, 1, 2));
            var player = new RewardController(service, 1);
            ClaimResult[] results = player.ClaimAll();
            Equal(3, results.Length);
            Equal(10, results[0].RewardId);
            Equal(ClaimStatus.Claimed, results[0].Status);
            Equal(ClaimStatus.InventoryFull, results[1].Status);
            Equal(ClaimStatus.Claimed, results[2].Status);
            Equal(ClaimStatus.InventoryFull, player.Claim(20).Status);
            Equal(3, service.InventoryCount(1));
        }

        /// <summary>并发单领与一键领取争抢同一份奖励，每轮只能有一个请求成功入包。</summary>
        [Test]
        public static void ConcurrentClaimAndClaimAllGrantExactlyOnce()
        {
            for (int round = 0; round < 20; round++)
            {
                var service = new RewardService(10, new Reward(10, 1, 2), new Reward(20, 1, 1));
                var player = new RewardController(service, 1);
                using (var start = new Barrier(2))
                {
                    Task<ClaimResult> single = Task.Factory.StartNew(() =>
                    {
                        start.SignalAndWait();
                        return player.Claim(10);
                    }, TaskCreationOptions.LongRunning);
                    start.SignalAndWait();
                    ClaimResult[] batch = player.ClaimAll();
                    ClaimStatus status = single.Result.Status;
                    Equal(true, status == ClaimStatus.Claimed || status == ClaimStatus.AlreadyClaimed);
                    Equal(status == ClaimStatus.Claimed ? ClaimStatus.AlreadyClaimed : ClaimStatus.Claimed,
                        batch[0].Status);
                    Equal(ClaimStatus.Claimed, batch[1].Status);
                    Equal(3, service.InventoryCount(1));
                }
            }
        }

        public static int Main()
        {
            int passed = 0;
            foreach (MethodInfo test in typeof(RewardTests).GetMethods(BindingFlags.Public | BindingFlags.Static))
            {
                if (!test.IsDefined(typeof(TestAttribute), false)) continue;
                try
                {
                    test.Invoke(null, null);
                    Console.WriteLine("PASS " + test.Name);
                    passed++;
                }
                catch (TargetInvocationException error)
                {
                    Console.Error.WriteLine("FAIL " + test.Name + Environment.NewLine + error.InnerException);
                    return 1;
                }
            }
            Console.WriteLine("{0} tests passed.", passed);
            return passed > 0 ? 0 : 1;
        }
    }
}
