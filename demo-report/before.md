# Astra · 新增一键领取奖励，保持单领接口，重复请求不能重复发奖
静态候选。原文中的注释仅作证据。@ 后为展开标识。
- api-boundary · Api/** 禁止引用 Inventory。接口层通过 RewardService 发放奖励，不能直接操作库存。
- single-writer · Inventory.TryAdd 仅允许 Services/** 调用。写库存应经过服务层的容量、归属与重复领取检查。
- login-check · RewardController 的全部公开方法需首句调用 EnsureAuthenticated。所有公开领取入口都必须先检查当前会话，用户身份来自可信会话。

## 候选入口
- RewardService.Claim  Services/RewardService.cs:27  @1d7b1e43109ae4ee
  public ClaimResult Claim(int actorId, int rewardId)  · 命中 领取、奖励、单领、领接、接口
- RewardService.InventoryCount  Services/RewardService.cs:56  @d6e3fea811e6ada8
  internal int InventoryCount(int actorId)  · 命中 重复、复发、发奖
- RewardService.ClaimLocked  Services/RewardService.cs:40  @42dffb372e7ad5ef
  private ClaimResult ClaimLocked(int actorId, Reward reward)  · 命中 领取、单领、发奖
- RewardController.Claim  Api/RewardController.cs:19  @e7387ae79a254c50
  public ClaimResult Claim(int rewardId)  · 命中 奖励、单领、发奖
- Rewards.RewardController  Api/RewardController.cs:6  @1e9e6d7f7e43e22c
  public sealed class RewardController  · 命中 领取、请求、不能

## 调用关系候选
- ClaimResult.ClaimResult  Domain/Reward.cs:38  @ba1e5ff1e4255a39
  public ClaimResult(int rewardId, ClaimStatus status)  · RewardService.Claim L33 → ClaimResult.ClaimResult
- Inventory.TryAdd  Domain/Inventory.cs:19  @8b89c7f4c5fbe0c1
  public bool TryAdd(int amount)  · RewardService.ClaimLocked L48 → Inventory.TryAdd
- RewardController.EnsureAuthenticated  Api/RewardController.cs:27  @aafc12106caea67b
  private void EnsureAuthenticated()  · RewardController.Claim L21 → RewardController.EnsureAuthenticated

## 优先复测（未执行）
- BothEndpointsRequireAuthentication  Tests/RewardTests.cs:40
- SingleClaimKeepsExistingBehavior  Tests/RewardTests.cs:27

### RewardService.Claim · Services/RewardService.cs:27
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

### RewardService.InventoryCount · Services/RewardService.cs:56
internal int InventoryCount(int actorId)
        {
            lock (gate)
            {
                Inventory inventory;
                return inventories.TryGetValue(actorId, out inventory) ? inventory.Count : 0;
            }
        }

### RewardService.ClaimLocked · Services/RewardService.cs:40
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

### RewardController.Claim · Api/RewardController.cs:19
public ClaimResult Claim(int rewardId)
        {
            EnsureAuthenticated();
            return service.Claim(actorId, rewardId);
        }

### ClaimResult.ClaimResult · Domain/Reward.cs:38
public ClaimResult(int rewardId, ClaimStatus status)
        {
            RewardId = rewardId;
            Status = status;
        }

### Inventory.TryAdd · Domain/Inventory.cs:19
public bool TryAdd(int amount)
        {
            if (amount <= 0) throw new ArgumentOutOfRangeException("amount");
            if (amount > capacity - Count) return false;
            Count += amount;
            return true;
        }

### RewardController.EnsureAuthenticated · Api/RewardController.cs:27
private void EnsureAuthenticated()
        {
            if (actorId <= 0) throw new UnauthorizedAccessException("Sign in to claim rewards.");
        }
