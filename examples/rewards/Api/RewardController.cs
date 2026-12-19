using System;

namespace Astra.Rewards
{
    /// <summary>由可信会话注入当前玩家编号，请求参数不能指定其他领取人。</summary>
    public sealed class RewardController
    {
        private readonly RewardService service;
        private readonly int actorId;

        public RewardController(RewardService service, int authenticatedPlayerId)
        {
            if (service == null) throw new ArgumentNullException("service");
            this.service = service;
            actorId = authenticatedPlayerId;
        }

        /// <summary>单领入口。登录后根据奖励编号校验归属并发奖。</summary>
        public ClaimResult Claim(int rewardId)
        {
            EnsureAuthenticated();
            return service.Claim(actorId, rewardId);
        }

        /// <summary>一键领取入口。只返回当前登录玩家本人每份奖励的处理结果。</summary>
        public ClaimResult[] ClaimAll()
        {
            EnsureAuthenticated();
            return service.ClaimAll(actorId);
        }

        /// <summary>统一鉴权，拒绝没有有效登录身份的请求。</summary>
        private void EnsureAuthenticated()
        {
            if (actorId <= 0) throw new UnauthorizedAccessException("Sign in to claim rewards.");
        }
    }
}
