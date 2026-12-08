<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ t('restocking.loadError') }}: {{ error }}</div>
    <div v-else>
      <div class="card">
        <div class="budget-header">
          <label class="card-title" for="restock-budget">{{ t('restocking.budgetLabel') }}</label>
          <span class="budget-value">{{ formatMoney(budget) }}</span>
        </div>
        <input
          id="restock-budget"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="maxBudget"
          :step="BUDGET_STEP"
          :disabled="submitting"
          :aria-valuetext="formatMoney(budget)"
          @input="clearResult"
        />
        <div class="budget-range">
          <span>{{ formatMoney(0) }}</span>
          <span>{{ formatMoney(maxBudget) }}</span>
        </div>
      </div>

      <div class="stats-grid summary-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.summary.budget') }}</div>
          <div class="stat-value">{{ formatMoney(budget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.summary.allocated') }}</div>
          <div class="stat-value">{{ formatMoney(allocated) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.summary.remaining') }}</div>
          <div class="stat-value">{{ formatMoney(remaining) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.summary.leadTime') }}</div>
          <div class="stat-value">
            {{ estimatedLeadTime === null ? '-' : t('restocking.days', { count: estimatedLeadTime }) }}
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }}</h3>
          <!-- Stays disabled after success so a second click cannot duplicate the order;
               the user changing the budget or selection clears placedOrderNumber -->
          <button
            type="button"
            class="place-order-button"
            :disabled="orderLines.length === 0 || submitting || placedOrderNumber !== null"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="placedOrderNumber" class="success-message" role="status">
          {{ t('restocking.orderPlaced', { orderNumber: placedOrderNumber }) }}
          <router-link to="/orders">{{ t('restocking.viewOrders') }}</router-link>
        </div>
        <div v-if="submitError" class="error" role="alert">
          {{ t('restocking.submitFailed') }}: {{ submitError }}
        </div>

        <div v-if="recommendation.length === 0" class="empty-state">{{ t('restocking.empty') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.include') }}</th>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.growth') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineCost') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in recommendation"
                :key="row.sku"
                :class="{ muted: row.quantity === 0 }"
              >
                <td>
                  <input
                    type="checkbox"
                    :checked="!row.excluded"
                    :disabled="submitting"
                    :aria-label="t('restocking.includeItem', { name: translateProductName(row.name) })"
                    @change="toggleItem(row.sku)"
                  />
                </td>
                <td>
                  <div class="item-name">{{ translateProductName(row.name) }}</div>
                  <div class="item-sku">{{ row.sku }}</div>
                </td>
                <td>
                  +{{ row.growth }}
                  <span v-if="row.growthRate !== null" class="growth-rate">
                    ({{ (row.growthRate * 100).toFixed(1) }}%)
                  </span>
                  <div v-if="row.ordered > 0" class="ordered-note">
                    {{ t('restocking.alreadyOrdered', { count: row.ordered }) }}
                  </div>
                </td>
                <td>
                  <strong>{{ row.quantity }}</strong>
                  <span v-if="row.partial" class="badge warning partial-badge">{{ t('restocking.partial') }}</span>
                </td>
                <td>{{ formatMoney(row.unitCost) }}</td>
                <td>{{ formatMoney(row.lineCost) }}</td>
                <td>{{ t('restocking.days', { count: row.leadTimeDays }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrencyWithDecimals } from '../utils/currency'

const BUDGET_STEP = 50

// Money is summed in integer cents to avoid floating point drift
const toCents = (amount) => Math.round(amount * 100)

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const loading = ref(true)
    const error = ref(null)
    const forecasts = ref([])
    const budget = ref(0)
    const excludedSkus = ref([])
    const submitting = ref(false)
    const submitError = ref(null)
    const placedOrderNumber = ref(null)

    // Only items with growing demand need restocking, fastest relative growth first
    const candidates = computed(() => {
      return forecasts.value
        .map(f => {
          const growth = f.forecasted_demand - f.current_demand
          return {
            sku: f.item_sku,
            name: f.item_name,
            growth,
            ordered: f.ordered_quantity,
            // Units still to buy after earlier restocking orders
            outstanding: Math.max(0, growth - f.ordered_quantity),
            growthRate: f.current_demand > 0 ? growth / f.current_demand : null,
            unitCost: f.unit_cost,
            leadTimeDays: f.lead_time_days
          }
        })
        .filter(item => item.growth > 0)
        // A null rate means demand started from zero, so it ranks first
        .sort((a, b) => (b.growthRate ?? Number.MAX_VALUE) - (a.growthRate ?? Number.MAX_VALUE))
    })

    // Slider tops out at the cost of covering all outstanding growth, rounded up to the next 100
    const maxBudget = computed(() => {
      const fullCents = candidates.value.reduce((sum, i) => sum + i.outstanding * toCents(i.unitCost), 0)
      return Math.ceil(fullCents / 10000) * 100
    })

    // Greedy allocation: each item takes as many units as the remaining budget allows,
    // and cheaper items further down can still use what is left over
    const recommendation = computed(() => {
      let remainingCents = toCents(budget.value)

      return candidates.value.map(item => {
        const excluded = excludedSkus.value.includes(item.sku)
        const unitCents = toCents(item.unitCost)
        const quantity = excluded ? 0 : Math.min(item.outstanding, Math.floor(remainingCents / unitCents))
        const lineCents = quantity * unitCents
        remainingCents -= lineCents

        return {
          ...item,
          excluded,
          quantity,
          partial: quantity > 0 && quantity < item.outstanding,
          lineCents,
          lineCost: lineCents / 100
        }
      })
    })

    const orderLines = computed(() => recommendation.value.filter(row => row.quantity > 0))

    const allocatedCents = computed(() => orderLines.value.reduce((sum, row) => sum + row.lineCents, 0))
    const allocated = computed(() => allocatedCents.value / 100)
    const remaining = computed(() => (toCents(budget.value) - allocatedCents.value) / 100)

    // The order is complete only when its slowest item arrives
    const estimatedLeadTime = computed(() => {
      if (orderLines.value.length === 0) return null
      return Math.max(...orderLines.value.map(row => row.leadTimeDays))
    })

    const formatMoney = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)

    const toggleItem = (sku) => {
      excludedSkus.value = excludedSkus.value.includes(sku)
        ? excludedSkus.value.filter(s => s !== sku)
        : [...excludedSkus.value, sku]
      clearResult()
    }

    // A previous result no longer describes the order once the user changes the inputs.
    // Called from user events, not a watcher, so the budget clamp below keeps the message
    const clearResult = () => {
      submitError.value = null
      placedOrderNumber.value = null
    }

    // Reload ordered quantities without the page spinner, then keep the budget on the slider
    const refreshForecasts = async () => {
      try {
        forecasts.value = await api.getDemandForecasts()
        budget.value = Math.min(budget.value, maxBudget.value)
      } catch (err) {
        error.value = err.message
      }
    }

    const loadForecasts = async () => {
      try {
        loading.value = true
        error.value = null
        forecasts.value = await api.getDemandForecasts()
        // Start at about half of the maximum, snapped to the slider step
        budget.value = Math.round(maxBudget.value / 2 / BUDGET_STEP) * BUDGET_STEP
      } catch (err) {
        error.value = err.message
      } finally {
        loading.value = false
      }
    }

    const placeOrder = async () => {
      try {
        submitting.value = true
        submitError.value = null
        placedOrderNumber.value = null
        const order = await api.createRestockOrder({
          budget: budget.value,
          items: orderLines.value.map(row => ({ sku: row.sku, quantity: row.quantity }))
        })
        placedOrderNumber.value = order.order_number
        await refreshForecasts()
      } catch (err) {
        // detail is a string for business errors but a list for schema validation errors
        const detail = err.response?.data?.detail
        submitError.value = typeof detail === 'string' ? detail : err.message
        // A rejection can mean another tab ordered first, so show current quantities
        await refreshForecasts()
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadForecasts)

    return {
      BUDGET_STEP,
      t,
      translateProductName,
      loading,
      error,
      budget,
      maxBudget,
      recommendation,
      orderLines,
      allocated,
      remaining,
      estimatedLeadTime,
      submitting,
      submitError,
      placedOrderNumber,
      formatMoney,
      toggleItem,
      clearResult,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #2563eb;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
  cursor: pointer;
}

.budget-range {
  display: flex;
  justify-content: space-between;
  font-size: 0.813rem;
  color: #64748b;
}

/* Four summary cards stay on one row at common desktop widths */
.summary-grid {
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
}

.summary-grid .stat-value {
  font-size: 1.75rem;
}

.place-order-button {
  padding: 0.625rem 1.25rem;
  background: #2563eb;
  color: white;
  border: none;
  border-radius: 8px;
  font-family: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s ease;
}

.place-order-button:hover:not(:disabled) {
  background: #1e40af;
}

.place-order-button:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.success-message {
  background: #d1fae5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin: 1rem 0;
  font-size: 0.938rem;
}

.success-message a {
  margin-left: 0.5rem;
  color: #065f46;
  font-weight: 600;
}

.empty-state {
  text-align: center;
  padding: 2rem;
  color: #64748b;
}

/* Mute the cells but not the checkbox, so the row still reads as toggleable */
tr.muted td:not(:first-child) {
  opacity: 0.45;
}

.item-name {
  font-weight: 500;
  color: #0f172a;
}

.item-sku,
.growth-rate {
  font-size: 0.813rem;
  color: #64748b;
}

.ordered-note {
  font-size: 0.813rem;
  color: #2563eb;
}

.partial-badge {
  margin-left: 0.5rem;
}
</style>
