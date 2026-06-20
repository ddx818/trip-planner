// 类型定义

export interface Location {
  longitude: number
  latitude: number
}

export interface Attraction {
  name: string
  address: string
  location: Location
  visit_duration: number
  description: string
  category?: string
  rating?: number
  image_url?: string
  ticket_price?: number
  route_from_previous?: string
}

export interface Meal {
  type: 'breakfast' | 'lunch' | 'dinner' | 'snack'
  name: string
  address?: string
  location?: Location
  description?: string
  estimated_cost?: number
}

export interface Hotel {
  name: string
  address: string
  location?: Location
  price_range: string
  rating: string
  distance: string
  type: string
  estimated_cost?: number
}

export interface Budget {
  total_attractions: number
  total_hotels: number
  total_meals: number
  total_transportation: number
  total: number
}

export interface DayPlan {
  date: string
  day_index: number
  description: string
  transportation: string
  accommodation: string
  hotel?: Hotel
  attractions: Attraction[]
  meals: Meal[]
}

export interface WeatherInfo {
  date: string
  day_weather: string
  night_weather: string
  day_temp: number
  night_temp: number
  wind_direction: string
  wind_power: string
}

export interface TripPlan {
  city: string
  start_date: string
  end_date: string
  days: DayPlan[]
  weather_info: WeatherInfo[]
  overall_suggestions: string
  budget?: Budget
}

export interface TripFormData {
  city: string
  start_date: string
  end_date: string
  travel_days: number
  transportation: string
  accommodation: string
  preferences: string[]
  free_text_input: string
  visited_filter: string
}

export interface TripPlanResponse {
  success: boolean
  message: string
  data?: TripPlan
}

export interface TripHistoryItem {
  id: number
  city: string
  travel_days: number
  preferences: string[]
  plan: TripPlan
  status: string
  created_at: string
}

export interface RatingItem {
  type: 'hotel' | 'restaurant'
  name: string
  score: number
  context_attraction?: string
}

export interface FeedbackRequest {
  city: string
  ratings: RatingItem[]
}

export interface PlanStatsResponse {
  total_started: number
  total_completed: number
  total_failed: number
  completion_rate: number
  review_reject_rate: number
  avg_hotel_score: number
  avg_restaurant_score: number
  rated_trips: number
  total_trips: number
  rated_ratio: number
  avg_duration_seconds: number
  recent_completed_plans: number
}
