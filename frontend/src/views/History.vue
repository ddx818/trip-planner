<template>
  <div class="history-page">
    <a-page-header title="旅行历史" @back="() => $router.push('/')" />

    <!-- 统计卡片 -->
    <a-row :gutter="16" style="margin-bottom: 24px">
      <a-col :span="4">
        <a-statistic title="总规划数" :value="stats.total_completed" suffix="次" />
      </a-col>
      <a-col :span="4">
        <a-statistic title="完成率" :value="stats.completion_rate * 100" suffix="%" :precision="1" />
      </a-col>
      <a-col :span="4">
        <a-statistic title="驳回率" :value="stats.review_reject_rate * 100" suffix="%" :precision="1"
          :value-style="{ color: stats.review_reject_rate > 0.3 ? '#cf1322' : '#3f8600' }" />
      </a-col>
      <a-col :span="4">
        <a-statistic title="酒店均分" :value="stats.avg_hotel_score" suffix="/10" :precision="1" />
      </a-col>
      <a-col :span="4">
        <a-statistic title="餐厅均分" :value="stats.avg_restaurant_score" suffix="/10" :precision="1" />
      </a-col>
      <a-col :span="4">
        <a-statistic title="回评率" :value="stats.rated_ratio * 100" suffix="%" :precision="1" />
      </a-col>
    </a-row>

    <a-spin :spinning="loading">
      <a-list
        :data-source="trips"
        :loading="loading"
        item-layout="vertical"
      >
        <template #renderItem="{ item }">
          <a-list-item>
            <a-card :title="`${item.city} · ${item.travel_days}天 · ${item.created_at?.slice(0, 10)}`">
              <template #extra>
                <a-tag :color="item.status === 'rated' ? 'green' : 'blue'">
                  {{ item.status === 'rated' ? '已评价' : '待评价' }}
                </a-tag>
              </template>

              <!-- 行程摘要 -->
              <div v-if="item.plan?.days" style="margin-bottom: 16px">
                <a-collapse>
                  <a-collapse-panel key="plan" header="查看行程详情">
                    <div v-for="day in item.plan.days" :key="day.day_index" style="margin-bottom: 12px">
                      <h4>第{{ day.day_index + 1 }}天</h4>
                      <a-tag v-for="attr in day.attractions" :key="attr.name" style="margin: 2px">
                        {{ attr.name }}
                      </a-tag>
                      <div v-if="day.hotel?.name" style="margin-top: 4px">
                        🏨 {{ day.hotel.name }} ({{ day.hotel.price_range }})
                      </div>
                      <div v-if="day.meals?.length">
                        🍽️
                        <span v-for="(meal, i) in day.meals" :key="i">
                          {{ meal.name }}{{ i < day.meals.length - 1 ? '、' : '' }}
                        </span>
                      </div>
                    </div>
                  </a-collapse-panel>
                </a-collapse>
              </div>

              <!-- 评分区 -->
              <div v-if="item.status !== 'rated'" style="border-top: 1px solid #f0f0f0; padding-top: 12px">
                <a-button type="primary" size="small" @click="startRating(item)">
                  评价此行程
                </a-button>
              </div>

              <!-- 展开评分表单 -->
              <div v-if="ratingTrip?.id === item.id" style="margin-top: 12px">
                <a-divider>评分 (0-10分)</a-divider>

                <div v-if="item.plan?.days">
                  <div v-for="day in item.plan.days" :key="'r' + day.day_index">
                    <!-- 酒店评分 -->
                    <div v-if="day.hotel?.name" style="margin-bottom: 8px">
                      <span>🏨 {{ day.hotel.name }}</span>
                      <a-rate
                        :value="getRating(item.id, 'hotel', day.hotel.name)"
                        :count="10"
                        @change="(v: number) => setRating(item.id, 'hotel', day.hotel!.name, v, day.attractions[day.attractions.length-1]?.name)"
                        style="margin-left: 8px"
                      />
                    </div>
                    <!-- 餐饮评分 -->
                    <div v-for="meal in day.meals" :key="meal.name" style="margin-bottom: 8px">
                      <span>🍽️ {{ meal.name }}</span>
                      <a-rate
                        :value="getRating(item.id, 'restaurant', meal.name)"
                        :count="10"
                        @change="(v: number) => setRating(item.id, 'restaurant', meal.name, v, day.attractions[0]?.name)"
                        style="margin-left: 8px"
                      />
                    </div>
                  </div>
                </div>

                <a-button type="primary" @click="submitRatings(item)" :loading="submitting" style="margin-top: 8px">
                  提交评价
                </a-button>
              </div>
            </a-card>
          </a-list-item>
        </template>
      </a-list>
    </a-spin>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { getTripHistory, submitFeedback, getTripStats } from '@/services/api'
import type { TripHistoryItem, RatingItem, PlanStatsResponse } from '@/types'

const loading = ref(false)
const submitting = ref(false)
const trips = ref<TripHistoryItem[]>([])
const ratingTrip = ref<TripHistoryItem | null>(null)
const stats = ref<PlanStatsResponse>({
  total_completed: 0, completion_rate: 0, review_reject_rate: 0,
  avg_hotel_score: 0, avg_restaurant_score: 0, rated_ratio: 0,
  total_started: 0, total_failed: 0, rated_trips: 0, total_trips: 0,
  avg_duration_seconds: 0, recent_completed_plans: 0
})
const ratingsMap = ref<Record<string, number>>({})
const contextMap = ref<Record<string, string>>({})

function ratingKey(tripId: number, type: string, name: string): string {
  return `${tripId}_${type}_${name}`
}

function getRating(tripId: number, type: string, name: string): number {
  return ratingsMap.value[ratingKey(tripId, type, name)] || 0
}

function setRating(tripId: number, type: string, name: string, value: number, contextAttraction?: string) {
  const key = ratingKey(tripId, type, name)
  ratingsMap.value[key] = value
  if (contextAttraction) {
    contextMap.value[key] = contextAttraction
  }
}

function startRating(trip: TripHistoryItem) {
  ratingTrip.value = trip
  ratingsMap.value = {}
  contextMap.value = {}
}

async function submitRatings(trip: TripHistoryItem) {
  const ratings: RatingItem[] = []
  for (const [key, score] of Object.entries(ratingsMap.value)) {
    const parts = key.split('_')
    const type = parts[1] as 'hotel' | 'restaurant'
    const name = parts.slice(2).join('_')
    if (score > 0) {
      ratings.push({ type, name, score, context_attraction: contextMap.value[key] })
    }
  }

  if (ratings.length === 0) {
    message.warning('请至少打一个分')
    return
  }

  submitting.value = true
  try {
    const result = await submitFeedback({ city: trip.city, ratings })
    message.success(result.message)
    trip.status = 'rated'
    ratingTrip.value = null
  } catch (e: any) {
    message.error(e.message || '提交失败')
  } finally {
    submitting.value = false
  }
}

onMounted(async () => {
  loading.value = true
  try {
    const [tripResult, statsResult] = await Promise.all([
      getTripHistory(),
      getTripStats().catch(() => null)  // 统计失败不影响历史列表
    ])
    trips.value = tripResult.data || []
    if (statsResult) {
      stats.value = statsResult
    }
  } catch (e: any) {
    message.error('加载历史记录失败')
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.history-page {
  max-width: 900px;
  margin: 0 auto;
  padding: 24px;
}
</style>
